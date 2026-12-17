"""Pruebas de negocio, RLS, concurrencia, Google Calendar simulado y consistencia."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import psycopg
import pytest

from citas_mcp.base_datos import BaseDatosCitas
from citas_mcp.modelos import (
    ZONA_GUATEMALA,
    ErrorAutorizacion,
    ErrorCalendario,
    ErrorConflictoHorario,
    ErrorEstadoInvalido,
    ErrorNoEncontrado,
    ErrorPoliticaCancelacion,
    ErrorValidacion,
    UsuarioAutenticado,
)
from citas_mcp.servicio_citas import ServicioCitas
from tests.conftest import _app_dsn
from tests.fake_calendar import CalendarioSimulado

CLIENTE_101 = UsuarioAutenticado(sub="cli-101", rol="cliente", cliente_id=101)
CLIENTE_102 = UsuarioAutenticado(sub="cli-102", rol="cliente", cliente_id=102)
CLIENTE_999 = UsuarioAutenticado(sub="cli-999", rol="cliente", cliente_id=999)
FARMACEUTICO_S1 = UsuarioAutenticado(sub="farm-1", rol="farmaceutico", sucursal_id=1)
FARMACEUTICO_S2 = UsuarioAutenticado(sub="farm-2", rol="farmaceutico", sucursal_id=2)
GERENTE = UsuarioAutenticado(sub="ger-1", rol="gerente")


def test_listar_servicios_y_consultar_disponibilidad(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    catalogo = servicio_citas.listar_servicios(CLIENTE_101)
    assert catalogo["total_servicios"] == 3
    nombres = {s["nombre"] for s in catalogo["servicios"]}
    assert "Consulta farmacéutica" in nombres
    assert catalogo["servicios"][0]["sucursales"] == [1, 2]

    # Bloque externo en Google Calendar (11:00-11:30 en sucursal 1)
    calendario_simulado.agregar_bloque_externo(
        1,
        datetime(2026, 12, 21, 11, 0, tzinfo=ZONA_GUATEMALA),
        datetime(2026, 12, 21, 11, 30, tzinfo=ZONA_GUATEMALA),
    )

    # En datos_prueba.sql para 2026-12-21 en sucursal 1:
    # 09:00-09:30 pertenece a cliente 101 y 10:00-10:30 pertenece a cliente 102.
    # Ninguno debe aparecer disponible (tampoco el de 102 aunque consulte 101), ni 11:00-11:30 (Calendar).
    disp = servicio_citas.consultar_disponibilidad(
        CLIENTE_101,
        servicio="Consulta farmacéutica",
        sucursal=1,
        fecha="2026-12-21",
    )
    inicios = {slot["inicio"] for slot in disp["espacios_disponibles"]}
    assert "2026-12-21T08:00:00-06:00" in inicios
    assert "2026-12-21T09:30:00-06:00" in inicios
    assert "2026-12-21T09:00:00-06:00" not in inicios
    assert "2026-12-21T10:00:00-06:00" not in inicios
    assert "2026-12-21T11:00:00-06:00" not in inicios
    # Nunca se exponen datos personales de otras citas en la disponibilidad
    for slot in disp["espacios_disponibles"]:
        assert set(slot.keys()) == {"inicio", "fin"}


def test_validaciones_disponibilidad_y_agendamiento(servicio_citas: ServicioCitas) -> None:
    # Fecha pasada
    with pytest.raises(ErrorValidacion, match="pasada"):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio=3, sucursal=1, fecha="2026-12-19"
        )

    # Servicio inexistente
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio="Servicio inexistente", sucursal=1, fecha="2026-12-21"
        )

    # Sucursal inexistente
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio=3, sucursal=99, fecha="2026-12-21"
        )

    # Día sin horario de atención (domingo 2026-12-27)
    disp_domingo = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio=3, sucursal=1, fecha="2026-12-27"
    )
    assert disp_domingo["total_disponibles"] == 0

    # Agendar en horario pasado
    with pytest.raises(ErrorValidacion, match="pasada"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-19T09:00:00-06:00"
        )

    # Agendar fuera de horario de atención (07:00 o 16:45 con duración 30 min excede 17:00)
    with pytest.raises(ErrorValidacion, match="fuera del horario"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T07:00:00-06:00"
        )
    with pytest.raises(ErrorValidacion, match="fuera del horario"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T16:45:00-06:00"
        )

    # Identificador inválido
    with pytest.raises(ErrorValidacion):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=0)


def test_agendar_exitoso_y_suplantacion_cliente_id_ignorada(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    # Cliente 101 intenta pasar cliente_id=999; debe ignorarse y agendarse a nombre de 101
    res = servicio_citas.agendar_cita(
        CLIENTE_101,
        servicio=3,
        sucursal=1,
        inicio="2026-12-21T11:30:00-06:00",
        cliente_id=999,
    )
    cita = res["cita"]
    assert cita["cliente_id"] == 101
    assert cita["sucursal_id"] == 1
    assert cita["estado"] == "programada"
    assert cita["asistencia"] is None
    assert cita["google_calendar_event_id"] is not None

    # Verificar que Google Calendar recibió el cita_id en propiedades privadas
    evento = calendario_simulado.eventos[cita["google_calendar_event_id"]]
    assert evento.private_properties["cita_id"] == str(cita["id"])
    assert evento.private_properties["sucursal_id"] == "1"

    # Cliente 999 no debe ver ninguna cita
    citas_999 = servicio_citas.mis_citas(CLIENTE_999)
    assert citas_999["total_citas"] == 0

    # Cliente 101 ve su cita recién creada junto con sus otras citas futuras
    citas_101 = servicio_citas.mis_citas(CLIENTE_101)
    ids_101 = {c["id"] for c in citas_101["citas"]}
    assert cita["id"] in ids_101
    assert all(c["cliente_id"] == 101 for c in citas_101["citas"])

    # Reserva duplicada en el mismo horario debe rechazarse
    with pytest.raises(ErrorConflictoHorario):
        servicio_citas.agendar_cita(
            CLIENTE_102,
            servicio=3,
            sucursal=1,
            inicio="2026-12-21T11:45:00-06:00",
        )


def test_agendamiento_concurrente_mismo_horario(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    def intentar_reserva(usuario: UsuarioAutenticado) -> str:
        try:
            servicio_citas.agendar_cita(
                usuario,
                servicio=3,
                sucursal=1,
                inicio="2026-12-22T14:00:00-06:00",
            )
            return "ok"
        except ErrorConflictoHorario:
            return "conflicto"

    with ThreadPoolExecutor(max_workers=2) as pool:
        futuros = [
            pool.submit(intentar_reserva, CLIENTE_101),
            pool.submit(intentar_reserva, CLIENTE_102),
        ]
        resultados = sorted(f.result() for f in futuros)

    assert resultados == ["conflicto", "ok"]
    agenda = servicio_citas.agenda_sucursal(GERENTE, sucursal=1, fecha="2026-12-22")
    assert agenda["total_citas"] == 1
    assert len(calendario_simulado.eventos) == 1


def test_cancelacion_propiedad_politica_y_cita_ajena(
    servicio_citas: ServicioCitas,
    calendario_simulado: CalendarioSimulado,
    reloj_controlado: list[datetime],
) -> None:
    # Crear cita con cliente 101 a las 13:00 del 2026-12-21
    res = servicio_citas.agendar_cita(
        CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T13:00:00-06:00"
    )
    cita_id = res["cita"]["id"]
    event_id = res["cita"]["google_calendar_event_id"]

    # Cliente 102 intenta cancelar la cita ajena de cliente 101 -> rechazado
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.cancelar_cita(CLIENTE_102, cita_id=cita_id)

    # Cancelación fuera de plazo (faltando 1 hora, política exige 2 horas)
    reloj_controlado[0] = datetime(2026, 12, 21, 12, 0, 0, tzinfo=ZONA_GUATEMALA)
    with pytest.raises(ErrorPoliticaCancelacion, match="2 horas"):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=cita_id)

    # Dentro del plazo permitido (faltando 3 horas) -> éxito y elimina evento en Calendar
    reloj_controlado[0] = datetime(2026, 12, 21, 10, 0, 0, tzinfo=ZONA_GUATEMALA)
    cancelada = servicio_citas.cancelar_cita(CLIENTE_101, cita_id=cita_id)
    assert cancelada["cita"]["estado"] == "cancelada"
    assert event_id not in calendario_simulado.eventos
    assert (1, event_id) in calendario_simulado.eventos_eliminados

    # Cancelar una cita ya cancelada -> estado incompatible
    with pytest.raises(ErrorEstadoInvalido):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=cita_id)

    # Horario liberado puede reservarse nuevamente por otro cliente
    nueva = servicio_citas.agendar_cita(
        CLIENTE_102, servicio=3, sucursal=1, inicio="2026-12-21T13:00:00-06:00"
    )
    assert nueva["cita"]["cliente_id"] == 102


def test_farmaceutico_restringido_a_su_sucursal_y_asistencia(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    # Farmacéutico de sucursal 1 agenda en sucursal 1 para cliente 104
    creada = servicio_citas.agendar_cita(
        FARMACEUTICO_S1,
        servicio=2,
        sucursal=1,
        inicio="2026-12-21T15:00:00-06:00",
        cliente_id=104,
    )
    cita_id = creada["cita"]["id"]
    event_id = creada["cita"]["google_calendar_event_id"]
    assert creada["cita"]["cliente_id"] == 104

    # Farmacéutico de sucursal 1 NO puede agendar ni ver agenda de sucursal 2
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agendar_cita(
            FARMACEUTICO_S1,
            servicio=2,
            sucursal=2,
            inicio="2026-12-21T15:00:00-06:00",
            cliente_id=104,
        )
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agenda_sucursal(FARMACEUTICO_S1, sucursal=2, fecha="2026-12-21")

    # Farmacéutico de sucursal 2 NO puede registrar asistencia ni cancelar cita de sucursal 1
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S2, cita_id=cita_id, asistio=True)
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.cancelar_cita(FARMACEUTICO_S2, cita_id=cita_id)

    # Farmacéutico de sucursal 1 registra asistencia=True -> completada y actualiza Calendar
    asist = servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=True)
    assert asist["cita"]["estado"] == "completada"
    assert asist["cita"]["asistencia"] is True
    assert calendario_simulado.eventos[event_id].private_properties["estado"] == "completada"
    assert calendario_simulado.eventos[event_id].private_properties["asistencia"] == "asistio"

    # No permite volver a registrar asistencia sobre una cita completada
    with pytest.raises(ErrorEstadoInvalido):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=False)

    # También prueba inasistencia (asistio=False -> no_asistio)
    creada2 = servicio_citas.agendar_cita(
        FARMACEUTICO_S1,
        servicio=2,
        sucursal=1,
        inicio="2026-12-21T15:30:00-06:00",
        cliente_id=105,
    )
    no_asist = servicio_citas.registrar_asistencia(
        FARMACEUTICO_S1, cita_id=creada2["cita"]["id"], asistio=False
    )
    assert no_asist["cita"]["estado"] == "no_asistio"
    assert no_asist["cita"]["asistencia"] is False


def test_gerente_solo_lectura_global(servicio_citas: ServicioCitas) -> None:
    agenda_s1 = servicio_citas.agenda_sucursal(GERENTE, sucursal=1, fecha="2026-12-21")
    agenda_s2 = servicio_citas.agenda_sucursal(GERENTE, sucursal=2, fecha="2026-12-21")
    assert agenda_s1["total_citas"] == 2
    assert agenda_s2["total_citas"] == 2

    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agendar_cita(
            GERENTE, servicio=3, sucursal=1, inicio="2026-12-21T15:00:00-06:00", cliente_id=101
        )
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.cancelar_cita(GERENTE, cita_id=1)
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.registrar_asistencia(GERENTE, cita_id=1, asistio=True)
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.mis_citas(GERENTE)


def test_reversion_y_compensacion_ante_fallos_google_calendar(
    servicio_citas: ServicioCitas,
    calendario_simulado: CalendarioSimulado,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Fallo de Google Calendar al agendar -> PostgreSQL revierte la cita
    calendario_simulado.fallar_en_crear = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T16:00:00-06:00"
        )
    calendario_simulado.fallar_en_crear = False

    agenda_despues = servicio_citas.agenda_sucursal(GERENTE, sucursal=1, fecha="2026-12-21")
    assert all(
        c["fecha_inicio"] != "2026-12-21T16:00:00-06:00" for c in agenda_despues["citas"]
    )

    # 2. Fallo al guardar event_id en PG tras crear evento en Calendar -> compensación elimina el evento
    def fallar_guardado(*args, **kwargs):
        raise psycopg.OperationalError("Fallo simulado guardando event_id")

    monkeypatch.setattr(servicio_citas._db, "guardar_evento_google_calendar", fallar_guardado)
    with pytest.raises(Exception):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T16:00:00-06:00"
        )
    monkeypatch.undo()
    assert len(calendario_simulado.eventos) == 0
    assert len(calendario_simulado.eventos_eliminados) == 1

    # 3. Fallo de Google Calendar al cancelar -> PostgreSQL revierte y la cita sigue programada
    creada = servicio_citas.agendar_cita(
        CLIENTE_101, servicio=3, sucursal=1, inicio="2026-12-21T16:00:00-06:00"
    )
    cita_id = creada["cita"]["id"]
    calendario_simulado.fallar_en_eliminar = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=cita_id)
    calendario_simulado.fallar_en_eliminar = False

    citas_101 = servicio_citas.mis_citas(CLIENTE_101)["citas"]
    cita_actual = next(c for c in citas_101 if c["id"] == cita_id)
    assert cita_actual["estado"] == "programada"

    # 4. Fallo de Google Calendar al registrar asistencia -> PostgreSQL revierte
    calendario_simulado.fallar_en_actualizar = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=True)
    calendario_simulado.fallar_en_actualizar = False

    agenda = servicio_citas.agenda_sucursal(FARMACEUTICO_S1, sucursal=1, fecha="2026-12-21")
    cita_actual = next(c for c in agenda["citas"] if c["id"] == cita_id)
    assert cita_actual["estado"] == "programada"
    assert cita_actual["asistencia"] is None


def test_aislamiento_contexto_seguridad_entre_transacciones(datos_pg_limpios: None) -> None:
    """Comprueba que reutilizar la misma conexión del pool no conserva variables RLS."""
    db_una_conexion = BaseDatosCitas(_app_dsn(), min_size=1, max_size=1)
    try:
        # Transacción 1: gerente ve todas las citas (4)
        with db_una_conexion.transaccion_autenticada(GERENTE) as cur:
            cur.execute("SELECT count(*) AS total FROM public.cita")
            assert cur.fetchone()["total"] == 4

        # Transacción 2 (misma conexión física): cliente 101 solo ve 2 citas
        with db_una_conexion.transaccion_autenticada(CLIENTE_101) as cur:
            cur.execute("SELECT count(*) AS total FROM public.cita")
            assert cur.fetchone()["total"] == 2

        # Transacción 3 (misma conexión física sin establecer contexto): RLS deniega todo (0)
        with db_una_conexion._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_setting('app.rol', true) AS rol, count(*) AS total FROM public.cita")
                fila = cur.fetchone()
                assert fila["rol"] in (None, "")
                assert fila["total"] == 0
            conn.rollback()
    finally:
        db_una_conexion.cerrar()
