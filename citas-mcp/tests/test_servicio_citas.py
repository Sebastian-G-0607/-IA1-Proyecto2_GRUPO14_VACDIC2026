"""Pruebas de negocio, catálogo oficial, RLS, concurrencia y calendario simulado sobre agenda."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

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
from tests.conftest import (
    CALENDARIO_FAKE_SUCURSAL_1,
    CALENDARIO_FAKE_SUCURSAL_3,
    _admin_dsn,
    _app_dsn,
)
from tests.fake_calendar import CalendarioSimulado

CLIENTE_101 = UsuarioAutenticado(sub="cli-101", rol="cliente", cliente_id=101, username="cli101")
CLIENTE_102 = UsuarioAutenticado(sub="cli-102", rol="cliente", cliente_id=102, username="cli102")
CLIENTE_999 = UsuarioAutenticado(sub="cli-999", rol="cliente", cliente_id=999, username="cli999")
FARMACEUTICO_S1 = UsuarioAutenticado(sub="farm-1", rol="farmaceutico", sucursal_id=1, username="farm.zona1")
FARMACEUTICO_S2 = UsuarioAutenticado(sub="farm-2", rol="farmaceutico", sucursal_id=2, username="farm.zona10")
GERENTE = UsuarioAutenticado(sub="ger-1", rol="gerente", username="gerente")


def test_catalogo_oficial_servicios_sucursales_y_vacunacion(
    servicio_citas: ServicioCitas,
) -> None:
    catalogo = servicio_citas.listar_servicios(CLIENTE_101, incluir_horarios=True)
    assert catalogo["total_servicios"] == 4

    por_id = {s["servicio_id"]: s for s in catalogo["servicios"]}
    assert set(por_id.keys()) == {"vacunacion", "presion", "glucosa", "asesoria"}

    assert por_id["vacunacion"]["nombre"] == "Vacunación"
    assert por_id["vacunacion"]["duracion_min"] == 20
    assert por_id["vacunacion"]["plazo_cancelacion_horas"] == 2
    assert por_id["vacunacion"]["sucursal_ids"] == [1, 3]

    assert por_id["presion"]["duracion_min"] == 10
    assert por_id["presion"]["plazo_cancelacion_horas"] == 1
    assert por_id["presion"]["sucursal_ids"] == [1, 2, 3, 4]

    assert por_id["glucosa"]["duracion_min"] == 15
    assert por_id["glucosa"]["plazo_cancelacion_horas"] == 1
    assert por_id["glucosa"]["sucursal_ids"] == [1, 2, 3, 4]

    assert por_id["asesoria"]["duracion_min"] == 30
    assert por_id["asesoria"]["plazo_cancelacion_horas"] == 4
    assert por_id["asesoria"]["sucursal_ids"] == [1, 2, 3, 4]

    # Vacunación no se ofrece en sucursales 2 (Zona 10) ni 4 (Escuintla)
    disp_vac_s2 = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio="vacunacion", sucursal=2, fecha="2026-12-21"
    )
    assert disp_vac_s2["total_disponibles"] == 0
    assert "no se ofrece" in disp_vac_s2["mensaje"].lower()

    with pytest.raises(ErrorValidacion, match="no se ofrece"):
        servicio_citas.agendar_cita(
            CLIENTE_101,
            servicio="vacunacion",
            sucursal=2,
            inicio="2026-12-21T11:00:00-06:00",
        )


def test_disponibilidad_horarios_sabado_y_freebusy(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    # Bloque externo en Google Calendar (11:00-11:30 en sucursal 1)
    calendario_simulado.agregar_bloque_externo(
        CALENDARIO_FAKE_SUCURSAL_1,
        datetime(2026, 12, 21, 11, 0, tzinfo=ZONA_GUATEMALA),
        datetime(2026, 12, 21, 11, 30, tzinfo=ZONA_GUATEMALA),
    )

    # En datos_prueba.sql para lunes 2026-12-21 en sucursal 1:
    # 09:00-09:30 (cliente 101) y 10:00-10:30 (cliente 102) están ocupados; 11:00-11:30 en Calendar.
    disp = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio="asesoria", sucursal=1, fecha="2026-12-21"
    )
    inicios = {slot["inicio"] for slot in disp["espacios_disponibles"]}
    assert "2026-12-21T08:00:00-06:00" in inicios
    assert "2026-12-21T09:30:00-06:00" in inicios
    assert "2026-12-21T09:00:00-06:00" not in inicios
    assert "2026-12-21T10:00:00-06:00" not in inicios
    assert "2026-12-21T11:00:00-06:00" not in inicios
    for slot in disp["espacios_disponibles"]:
        assert set(slot.keys()) == {"inicio", "fin"}

    # Horario de sábado (2026-12-26): 09:00 a 13:00
    disp_sab = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio="vacunacion", sucursal=1, fecha="2026-12-26"
    )
    assert disp_sab["espacios_disponibles"][0]["inicio"] == "2026-12-26T09:00:00-06:00"
    assert disp_sab["espacios_disponibles"][-1]["fin"] == "2026-12-26T13:00:00-06:00"
    assert disp_sab["total_disponibles"] == 12  # 4 horas / 20 min

    # Sábado fuera de 09:00-13:00 debe rechazarse
    with pytest.raises(ErrorValidacion, match="fuera del horario"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="vacunacion", sucursal=1, inicio="2026-12-26T08:30:00-06:00"
        )
    with pytest.raises(ErrorValidacion, match="fuera del horario"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="vacunacion", sucursal=1, inicio="2026-12-26T12:50:00-06:00"
        )

    # Sábado dentro de 09:00-13:00 debe permitirse
    ok_sab = servicio_citas.agendar_cita(
        CLIENTE_101, servicio="vacunacion", sucursal=1, inicio="2026-12-26T09:00:00-06:00"
    )
    assert ok_sab["cita"]["fin"] == "2026-12-26T09:20:00-06:00"

    # Domingo (2026-12-27): sin horario de atención
    disp_dom = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio="presion", sucursal=1, fecha="2026-12-27"
    )
    assert disp_dom["total_disponibles"] == 0


def test_sucursal_sin_calendario_valido_retorna_error_controlado_sin_crear_cita(
    servicio_citas: ServicioCitas,
) -> None:
    # Sucursales 3 y 4 tienen REEMPLAZAR_calendario_N@... en el estado base
    with pytest.raises(ErrorCalendario, match="Quetzaltenango"):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio="vacunacion", sucursal=3, fecha="2026-12-21"
        )

    with pytest.raises(ErrorCalendario, match="Escuintla"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="presion", sucursal=4, inicio="2026-12-21T10:00:00-06:00"
        )

    # Confirmar que no se registró ninguna cita inconsistente en sucursal 4
    agenda_s4 = servicio_citas.agenda_sucursal(GERENTE, sucursal=4, fecha="2026-12-21")
    assert agenda_s4["total_citas"] == 0

    # Al configurar un calendario válido para sucursal 3, vacunación en Quetzaltenango funciona
    with psycopg.connect(_admin_dsn(), autocommit=True) as conn:
        conn.execute(
            "UPDATE agenda.horario_atencion SET calendario_google = %s WHERE sucursal_id = 3",
            (CALENDARIO_FAKE_SUCURSAL_3,),
        )
    disp_s3 = servicio_citas.consultar_disponibilidad(
        CLIENTE_101, servicio="vacunacion", sucursal=3, fecha="2026-12-21"
    )
    assert disp_s3["sucursal_nombre"] == "Quetzaltenango"
    assert disp_s3["total_disponibles"] > 0


def test_validaciones_disponibilidad_y_agendamiento(servicio_citas: ServicioCitas) -> None:
    with pytest.raises(ErrorValidacion, match="pasada"):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio="asesoria", sucursal=1, fecha="2026-12-19"
        )

    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio="inexistente", sucursal=1, fecha="2026-12-21"
        )

    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.consultar_disponibilidad(
            CLIENTE_101, servicio="asesoria", sucursal=99, fecha="2026-12-21"
        )

    with pytest.raises(ErrorValidacion, match="pasada"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-19T09:00:00-06:00"
        )

    with pytest.raises(ErrorValidacion, match="fuera del horario"):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-21T07:00:00-06:00"
        )

    with pytest.raises(ErrorValidacion):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=0)


def test_agendar_exitoso_y_suplantacion_cliente_id_ignorada(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    res = servicio_citas.agendar_cita(
        CLIENTE_101,
        servicio="asesoria",
        sucursal=1,
        inicio="2026-12-21T11:30:00-06:00",
        cliente_id=999,
    )
    cita = res["cita"]
    assert cita["cliente_id"] == 101
    assert cita["sucursal_id"] == 1
    assert cita["servicio_id"] == "asesoria"
    assert cita["estado"] == "activa"
    assert cita["asistio"] is None
    assert cita["creada_por"] == "cliente"
    assert cita["google_event_id"] is not None

    evento = calendario_simulado.eventos[cita["google_event_id"]]
    assert evento.private_properties["cita_id"] == str(cita["cita_id"])
    assert evento.private_properties["servicio_id"] == "asesoria"

    assert servicio_citas.mis_citas(CLIENTE_999)["total_citas"] == 0

    citas_101 = servicio_citas.mis_citas(CLIENTE_101)
    ids_101 = {c["cita_id"] for c in citas_101["citas"]}
    assert cita["cita_id"] in ids_101
    assert all(c["cliente_id"] == 101 for c in citas_101["citas"])

    # Traslape rechazado
    with pytest.raises(ErrorConflictoHorario):
        servicio_citas.agendar_cita(
            CLIENTE_102,
            servicio="asesoria",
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
                servicio="asesoria",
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


def test_cancelacion_por_plazo_de_cada_servicio_y_cita_ajena(
    servicio_citas: ServicioCitas,
    calendario_simulado: CalendarioSimulado,
    reloj_controlado: list[datetime],
) -> None:
    # Crear cita de asesoria (plazo 4h) a las 15:00 y presion (plazo 1h) a las 14:00
    c_asesoria = servicio_citas.agendar_cita(
        CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-21T15:00:00-06:00"
    )["cita"]
    c_presion = servicio_citas.agendar_cita(
        CLIENTE_101, servicio="presion", sucursal=1, inicio="2026-12-21T14:00:00-06:00"
    )["cita"]

    # Cliente 102 no puede cancelar cita ajena
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.cancelar_cita(CLIENTE_102, cita_id=c_asesoria["cita_id"])

    # A las 12:30 (faltan 2h30 para asesoria [4h] y 1h30 para presion [1h]):
    # asesoria debe RECHAZARSE (falta menos de 4h), presion debe PERMITIRSE (falta >= 1h)
    reloj_controlado[0] = datetime(2026, 12, 21, 12, 30, 0, tzinfo=ZONA_GUATEMALA)
    with pytest.raises(ErrorPoliticaCancelacion, match="4 horas"):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=c_asesoria["cita_id"])

    canc_pres = servicio_citas.cancelar_cita(CLIENTE_101, cita_id=c_presion["cita_id"])
    assert canc_pres["cita"]["estado"] == "cancelada"
    assert c_presion["google_event_id"] not in calendario_simulado.eventos

    # A las 10:30 (faltan 4h30 para asesoria [4h]): ahora sí se permite cancelar
    reloj_controlado[0] = datetime(2026, 12, 21, 10, 30, 0, tzinfo=ZONA_GUATEMALA)
    canc_ases = servicio_citas.cancelar_cita(CLIENTE_101, cita_id=c_asesoria["cita_id"])
    assert canc_ases["cita"]["estado"] == "cancelada"

    # Cancelar cita ya cancelada -> ErrorEstadoInvalido
    with pytest.raises(ErrorEstadoInvalido):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=c_asesoria["cita_id"])

    # Horario liberado puede reservarse nuevamente por otro cliente
    nueva = servicio_citas.agendar_cita(
        CLIENTE_102, servicio="asesoria", sucursal=1, inicio="2026-12-21T15:00:00-06:00"
    )
    assert nueva["cita"]["cliente_id"] == 102


def test_farmaceutico_restringido_a_su_sucursal_y_asistencia(
    servicio_citas: ServicioCitas, calendario_simulado: CalendarioSimulado
) -> None:
    creada = servicio_citas.agendar_cita(
        FARMACEUTICO_S1,
        servicio="glucosa",
        sucursal=1,
        inicio="2026-12-21T15:00:00-06:00",
        cliente_id=104,
    )["cita"]
    cita_id = creada["cita_id"]
    event_id = creada["google_event_id"]
    assert creada["cliente_id"] == 104
    assert creada["creada_por"] == "farmaceutico"

    # Restringido a su sucursal
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agendar_cita(
            FARMACEUTICO_S1,
            servicio="glucosa",
            sucursal=2,
            inicio="2026-12-21T15:00:00-06:00",
            cliente_id=104,
        )
    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agenda_sucursal(FARMACEUTICO_S1, sucursal=2, fecha="2026-12-21")

    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S2, cita_id=cita_id, asistio=True)
    with pytest.raises(ErrorNoEncontrado):
        servicio_citas.cancelar_cita(FARMACEUTICO_S2, cita_id=cita_id)

    # Registrar asistio=True mantiene estado='activa' y actualiza Google Calendar
    asist = servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=True)
    assert asist["cita"]["estado"] == "activa"
    assert asist["cita"]["asistio"] is True
    assert calendario_simulado.eventos[event_id].private_properties["asistio"] == "true"

    # No permite volver a registrar asistencia ni cancelar después de registrar asistencia
    with pytest.raises(ErrorEstadoInvalido):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=False)
    with pytest.raises(ErrorEstadoInvalido):
        servicio_citas.cancelar_cita(FARMACEUTICO_S1, cita_id=cita_id)

    # Registrar asistio=False también mantiene estado='activa'
    creada2 = servicio_citas.agendar_cita(
        FARMACEUTICO_S1,
        servicio="presion",
        sucursal=1,
        inicio="2026-12-21T15:30:00-06:00",
        cliente_id=105,
    )["cita"]
    no_asist = servicio_citas.registrar_asistencia(
        FARMACEUTICO_S1, cita_id=creada2["cita_id"], asistio=False
    )
    assert no_asist["cita"]["estado"] == "activa"
    assert no_asist["cita"]["asistio"] is False


def test_gerente_solo_lectura_global(servicio_citas: ServicioCitas) -> None:
    agenda_s1 = servicio_citas.agenda_sucursal(GERENTE, sucursal=1, fecha="2026-12-21")
    agenda_s2 = servicio_citas.agenda_sucursal(GERENTE, sucursal=2, fecha="2026-12-21")
    agenda_s3 = servicio_citas.agenda_sucursal(GERENTE, sucursal=3, fecha="2026-12-21")
    assert agenda_s1["total_citas"] == 2
    assert agenda_s2["total_citas"] == 2
    assert agenda_s3["sucursal_nombre"] == "Quetzaltenango"

    with pytest.raises(ErrorAutorizacion):
        servicio_citas.agendar_cita(
            GERENTE, servicio="asesoria", sucursal=1, inicio="2026-12-21T15:00:00-06:00", cliente_id=101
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
    calendario_simulado.fallar_en_crear = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-21T16:00:00-06:00"
        )
    calendario_simulado.fallar_en_crear = False

    agenda_despues = servicio_citas.agenda_sucursal(GERENTE, sucursal=1, fecha="2026-12-21")
    assert all(c["inicio"] != "2026-12-21T16:00:00-06:00" for c in agenda_despues["citas"])

    def fallar_guardado(*args, **kwargs):
        raise psycopg.OperationalError("Fallo simulado guardando google_event_id")

    monkeypatch.setattr(servicio_citas._db, "guardar_evento_google_calendar", fallar_guardado)
    with pytest.raises(Exception):
        servicio_citas.agendar_cita(
            CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-21T16:00:00-06:00"
        )
    monkeypatch.undo()
    assert len(calendario_simulado.eventos) == 0
    assert len(calendario_simulado.eventos_eliminados) == 1

    creada = servicio_citas.agendar_cita(
        CLIENTE_101, servicio="asesoria", sucursal=1, inicio="2026-12-21T16:00:00-06:00"
    )["cita"]
    cita_id = creada["cita_id"]

    calendario_simulado.fallar_en_eliminar = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.cancelar_cita(CLIENTE_101, cita_id=cita_id)
    calendario_simulado.fallar_en_eliminar = False

    citas_101 = servicio_citas.mis_citas(CLIENTE_101)["citas"]
    assert next(c for c in citas_101 if c["cita_id"] == cita_id)["estado"] == "activa"

    calendario_simulado.fallar_en_actualizar = True
    with pytest.raises(ErrorCalendario):
        servicio_citas.registrar_asistencia(FARMACEUTICO_S1, cita_id=cita_id, asistio=True)
    calendario_simulado.fallar_en_actualizar = False

    agenda = servicio_citas.agenda_sucursal(FARMACEUTICO_S1, sucursal=1, fecha="2026-12-21")
    cita_actual = next(c for c in agenda["citas"] if c["cita_id"] == cita_id)
    assert cita_actual["estado"] == "activa"
    assert cita_actual["asistio"] is None


def test_aislamiento_contexto_seguridad_entre_transacciones(datos_pg_limpios: None) -> None:
    """Comprueba que reutilizar la misma conexión del pool no conserva variables RLS."""
    db_una_conexion = BaseDatosCitas(_app_dsn(), min_size=1, max_size=1)
    try:
        with db_una_conexion.transaccion_autenticada(GERENTE) as cur:
            cur.execute("SELECT count(*) AS total FROM agenda.cita")
            assert cur.fetchone()["total"] == 4

        with db_una_conexion.transaccion_autenticada(CLIENTE_101) as cur:
            cur.execute("SELECT count(*) AS total FROM agenda.cita")
            assert cur.fetchone()["total"] == 2

        with db_una_conexion._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT current_setting('app.rol', true) AS rol, count(*) AS total FROM agenda.cita"
                )
                fila = cur.fetchone()
                assert fila["rol"] in (None, "")
                assert fila["total"] == 0
            conn.rollback()
    finally:
        db_una_conexion.cerrar()
