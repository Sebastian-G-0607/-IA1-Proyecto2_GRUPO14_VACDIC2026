"""Lógica de negocio de citas, disponibilidad, validaciones y consistencia sobre agenda."""

from __future__ import annotations

import logging
import unicodedata
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any

from citas_mcp.autenticacion import exigir_rol
from citas_mcp.base_datos import BaseDatosCitas
from citas_mcp.google_calendar import ClienteCalendario
from citas_mcp.modelos import (
    DIAS_SEMANA_ES,
    ZONA_GUATEMALA,
    ZONA_HORARIA_NOMBRE,
    ErrorAutorizacion,
    ErrorCalendario,
    ErrorConflictoHorario,
    ErrorEstadoInvalido,
    ErrorNoEncontrado,
    ErrorPoliticaCancelacion,
    ErrorValidacion,
    HorarioAtencion,
    IntervaloTiempo,
    Servicio,
    SucursalInfo,
    UsuarioAutenticado,
    es_calendario_google_valido,
)

logger = logging.getLogger(__name__)

ROLES_LECTURA_CATALOGO = frozenset({"cliente", "farmaceutico", "gerente"})
ROLES_AGENDAR_CANCELAR = frozenset({"cliente", "farmaceutico"})
ROLES_AGENDA_SUCURSAL = frozenset({"farmaceutico", "gerente"})
ROL_CLIENTE = frozenset({"cliente"})
ROL_FARMACEUTICO = frozenset({"farmaceutico"})


def _normalizar_texto(texto: str) -> str:
    nfkd = unicodedata.normalize("NFKD", texto.strip().lower())
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _parsear_entero_positivo(valor: Any, nombre_campo: str) -> int:
    if isinstance(valor, bool) or valor is None:
        raise ErrorValidacion(f"El parámetro '{nombre_campo}' debe ser un número entero positivo.")
    if isinstance(valor, int):
        entero = valor
    elif isinstance(valor, str) and valor.strip().isdigit():
        entero = int(valor.strip())
    else:
        raise ErrorValidacion(f"El parámetro '{nombre_campo}' debe ser un número entero positivo.")

    if entero <= 0:
        raise ErrorValidacion(f"El parámetro '{nombre_campo}' debe ser mayor que cero.")
    return entero


def _parsear_fecha(fecha_raw: Any) -> date:
    if not isinstance(fecha_raw, str) or not fecha_raw.strip():
        raise ErrorValidacion("La fecha debe indicarse en formato ISO YYYY-MM-DD.")
    texto = fecha_raw.strip()
    if len(texto) != 10:
        raise ErrorValidacion("La fecha debe tener exactamente el formato YYYY-MM-DD.")
    try:
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise ErrorValidacion("La fecha indicada no es válida. Usa el formato YYYY-MM-DD.") from exc


def _parsear_fecha_hora(inicio_raw: Any) -> datetime:
    if not isinstance(inicio_raw, str) or not inicio_raw.strip():
        raise ErrorValidacion(
            "La fecha y hora de inicio debe indicarse en formato ISO-8601 (ej. 2026-12-21T09:00:00-06:00)."
        )
    texto = inicio_raw.strip()
    if len(texto) <= 10:
        raise ErrorValidacion(
            "Debes especificar fecha y hora completa de inicio (ej. 2026-12-21T09:00:00-06:00)."
        )
    if texto.endswith("Z"):
        texto = texto[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(texto)
    except ValueError as exc:
        raise ErrorValidacion(
            "Formato de fecha y hora inválido. Usa ISO-8601 (ej. 2026-12-21T09:00:00-06:00)."
        ) from exc

    if dt.tzinfo is None:
        return dt.replace(tzinfo=ZONA_GUATEMALA)
    return dt.astimezone(ZONA_GUATEMALA)


def _combinar_gt(fecha: date, hora: time) -> datetime:
    return datetime(
        fecha.year,
        fecha.month,
        fecha.day,
        hora.hour,
        hora.minute,
        hora.second,
        hora.microsecond,
        tzinfo=ZONA_GUATEMALA,
    )


class ServicioCitas:
    """Orquesta validaciones, transacciones PostgreSQL (RLS) y sincronización con Google Calendar."""

    def __init__(
        self,
        *,
        db: BaseDatosCitas,
        calendario: ClienteCalendario,
        reloj: Callable[[], datetime] | None = None,
    ) -> None:
        self._db = db
        self._calendario = calendario
        self._reloj = reloj or (lambda: datetime.now(ZONA_GUATEMALA))

    def _ahora_gt(self) -> datetime:
        ahora = self._reloj()
        if ahora.tzinfo is None:
            return ahora.replace(tzinfo=ZONA_GUATEMALA)
        return ahora.astimezone(ZONA_GUATEMALA)

    def _resolver_servicio(self, cur: Any, servicio_ref: Any) -> Servicio:
        if not isinstance(servicio_ref, str) or not servicio_ref.strip():
            raise ErrorValidacion(
                "Debes indicar un identificador textual de servicio (ej. vacunacion, presion, glucosa, asesoria) o su nombre."
            )

        limpio = servicio_ref.strip()
        servicio = self._db.buscar_servicio_por_id(cur, limpio)
        if servicio is not None:
            return servicio

        servicio = self._db.buscar_servicio_por_nombre(cur, limpio)
        if servicio is not None:
            return servicio

        # Coincidencia tolerante a acentos sobre el catálogo oficial almacenado en PostgreSQL
        objetivo = _normalizar_texto(limpio)
        for candidato in self._db.listar_servicios(cur):
            if (
                _normalizar_texto(candidato.servicio_id) == objetivo
                or _normalizar_texto(candidato.nombre) == objetivo
            ):
                return candidato

        raise ErrorNoEncontrado(f"No existe el servicio solicitado ('{limpio}').")

    def _obtener_sucursal_o_error(self, cur: Any, sucursal_id: int) -> SucursalInfo:
        sucursal = self._db.obtener_sucursal(cur, sucursal_id)
        if sucursal is None:
            raise ErrorNoEncontrado(
                f"La sucursal {sucursal_id} no existe o no tiene horarios registrados."
            )
        return sucursal

    @staticmethod
    def _exigir_calendario_valido(calendar_id: str | None, sucursal: SucursalInfo) -> str:
        if not es_calendario_google_valido(calendar_id):
            raise ErrorCalendario(
                f"La sucursal {sucursal.sucursal_id} ({sucursal.sucursal_nombre}) aún no tiene "
                "un calendario válido de Google Calendar configurado."
            )
        assert calendar_id is not None
        return calendar_id.strip()

    @staticmethod
    def _verificar_en_horario_atencion(
        horarios: list[HorarioAtencion],
        inicio: datetime,
        fin: datetime,
    ) -> HorarioAtencion | None:
        if inicio.date() != fin.date():
            return None
        hora_inicio = inicio.timetz().replace(tzinfo=None)
        hora_fin = fin.timetz().replace(tzinfo=None)
        for bloque in horarios:
            if bloque.hora_inicio <= hora_inicio and hora_fin <= bloque.hora_fin:
                return bloque
        return None

    def obtener_politica_cancelacion(self, usuario: UsuarioAutenticado) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_LECTURA_CATALOGO)
        with self._db.transaccion_autenticada(usuario) as cur:
            servicios = self._db.listar_servicios(cur)

        plazos_por_servicio = [
            {
                "servicio_id": srv.servicio_id,
                "nombre": srv.nombre,
                "plazo_cancelacion_horas": srv.plazo_cancelacion_horas,
            }
            for srv in servicios
        ]

        return {
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "estados_cancelables": ["activa"],
            "roles_permitidos": ["cliente", "farmaceutico"],
            "plazos_por_servicio": plazos_por_servicio,
            "reglas": [
                "El plazo mínimo de anticipación para cancelar se obtiene por servicio desde agenda.servicio.plazo_cancelacion_horas.",
                "Solo pueden cancelarse citas en estado 'activa' sin asistencia registrada.",
                "Un cliente únicamente puede cancelar sus propias citas.",
                "Un farmacéutico únicamente puede cancelar citas pertenecientes a su sucursal.",
                "El rol gerente dispone exclusivamente de acceso de solo lectura.",
                "Al cancelar una cita, el espacio queda disponible y se elimina el evento en Google Calendar.",
            ],
        }

    def listar_servicios(
        self, usuario: UsuarioAutenticado, *, incluir_horarios: bool = False
    ) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_LECTURA_CATALOGO)
        with self._db.transaccion_autenticada(usuario) as cur:
            servicios = self._db.listar_servicios(cur)
            horarios = self._db.listar_horarios(cur)

        horarios_por_servicio: dict[str, list[HorarioAtencion]] = {}
        for horario in horarios:
            horarios_por_servicio.setdefault(horario.servicio_id, []).append(horario)

        resultado_servicios: list[dict[str, Any]] = []
        for srv in servicios:
            bloques = horarios_por_servicio.get(srv.servicio_id, [])
            mapa_sucursales: dict[int, dict[str, Any]] = {}
            for b in bloques:
                if b.sucursal_id not in mapa_sucursales:
                    mapa_sucursales[b.sucursal_id] = {
                        "sucursal_id": b.sucursal_id,
                        "sucursal_nombre": b.sucursal_nombre,
                        "calendario_configurado": es_calendario_google_valido(b.calendario_google),
                    }
            sucursales_ordenadas = [mapa_sucursales[sid] for sid in sorted(mapa_sucursales)]
            item: dict[str, Any] = {
                "servicio_id": srv.servicio_id,
                "nombre": srv.nombre,
                "duracion_min": srv.duracion_min,
                "plazo_cancelacion_horas": srv.plazo_cancelacion_horas,
                "sucursal_ids": sorted(mapa_sucursales.keys()),
                "sucursales": sucursales_ordenadas,
            }
            if incluir_horarios:
                item["horarios_atencion"] = [
                    {
                        "sucursal_id": b.sucursal_id,
                        "sucursal_nombre": b.sucursal_nombre,
                        "dia_semana": b.dia_semana,
                        "dia_nombre": DIAS_SEMANA_ES.get(b.dia_semana, str(b.dia_semana)),
                        "hora_inicio": b.hora_inicio.strftime("%H:%M"),
                        "hora_fin": b.hora_fin.strftime("%H:%M"),
                        "calendario_configurado": es_calendario_google_valido(b.calendario_google),
                    }
                    for b in bloques
                ]
            resultado_servicios.append(item)

        return {
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "total_servicios": len(resultado_servicios),
            "servicios": resultado_servicios,
        }

    def consultar_disponibilidad(
        self,
        usuario: UsuarioAutenticado,
        *,
        servicio: Any,
        sucursal: Any,
        fecha: Any,
    ) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_LECTURA_CATALOGO)
        sucursal_id = _parsear_entero_positivo(sucursal, "sucursal")
        fecha_obj = _parsear_fecha(fecha)
        ahora = self._ahora_gt()

        if fecha_obj < ahora.date():
            raise ErrorValidacion("No se puede consultar disponibilidad para una fecha pasada.")

        with self._db.transaccion_autenticada(usuario) as cur:
            srv = self._resolver_servicio(cur, servicio)
            suc_info = self._obtener_sucursal_o_error(cur, sucursal_id)

            horarios_sucursal = self._db.listar_horarios(
                cur,
                servicio_id=srv.servicio_id,
                sucursal_id=sucursal_id,
            )
            if not horarios_sucursal:
                return {
                    "servicio": {
                        "servicio_id": srv.servicio_id,
                        "nombre": srv.nombre,
                        "duracion_min": srv.duracion_min,
                        "plazo_cancelacion_horas": srv.plazo_cancelacion_horas,
                    },
                    "sucursal_id": suc_info.sucursal_id,
                    "sucursal_nombre": suc_info.sucursal_nombre,
                    "fecha": fecha_obj.isoformat(),
                    "zona_horaria": ZONA_HORARIA_NOMBRE,
                    "espacios_disponibles": [],
                    "total_disponibles": 0,
                    "mensaje": (
                        f"El servicio '{srv.nombre}' no se ofrece en la sucursal "
                        f"{suc_info.sucursal_id} ({suc_info.sucursal_nombre})."
                    ),
                }

            dia_iso = fecha_obj.isoweekday()
            horarios = [h for h in horarios_sucursal if h.dia_semana == dia_iso]
            if not horarios:
                return {
                    "servicio": {
                        "servicio_id": srv.servicio_id,
                        "nombre": srv.nombre,
                        "duracion_min": srv.duracion_min,
                        "plazo_cancelacion_horas": srv.plazo_cancelacion_horas,
                    },
                    "sucursal_id": suc_info.sucursal_id,
                    "sucursal_nombre": suc_info.sucursal_nombre,
                    "fecha": fecha_obj.isoformat(),
                    "zona_horaria": ZONA_HORARIA_NOMBRE,
                    "espacios_disponibles": [],
                    "total_disponibles": 0,
                    "mensaje": "No hay horario de atención configurado para esa fecha.",
                }

            calendar_id = self._exigir_calendario_valido(horarios[0].calendario_google, suc_info)
            ventana_inicio = _combinar_gt(fecha_obj, min(h.hora_inicio for h in horarios))
            ventana_fin = _combinar_gt(fecha_obj, max(h.hora_fin for h in horarios))
            ocupados_pg = self._db.obtener_bloques_ocupados(
                cur, sucursal_id, ventana_inicio, ventana_fin
            )

        ocupados_gcal = self._calendario.consultar_ocupado(
            calendar_id=calendar_id,
            sucursal_id=sucursal_id,
            inicio=ventana_inicio,
            fin=ventana_fin,
        )
        ocupados = [*ocupados_pg, *ocupados_gcal]

        paso = timedelta(minutes=srv.duracion_min)
        espacios: list[dict[str, str]] = []
        vistos: set[datetime] = set()

        for bloque in horarios:
            cursor_dt = _combinar_gt(fecha_obj, bloque.hora_inicio)
            limite_dt = _combinar_gt(fecha_obj, bloque.hora_fin)
            while cursor_dt + paso <= limite_dt:
                candidato = IntervaloTiempo(inicio=cursor_dt, fin=cursor_dt + paso)
                if candidato.inicio > ahora and candidato.inicio not in vistos:
                    if not any(candidato.se_traslapa_con(oc) for oc in ocupados):
                        vistos.add(candidato.inicio)
                        espacios.append(
                            {
                                "inicio": candidato.inicio.isoformat(),
                                "fin": candidato.fin.isoformat(),
                            }
                        )
                cursor_dt += paso

        return {
            "servicio": {
                "servicio_id": srv.servicio_id,
                "nombre": srv.nombre,
                "duracion_min": srv.duracion_min,
                "plazo_cancelacion_horas": srv.plazo_cancelacion_horas,
            },
            "sucursal_id": suc_info.sucursal_id,
            "sucursal_nombre": suc_info.sucursal_nombre,
            "fecha": fecha_obj.isoformat(),
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "espacios_disponibles": espacios,
            "total_disponibles": len(espacios),
        }

    def agendar_cita(
        self,
        usuario: UsuarioAutenticado,
        *,
        servicio: Any,
        sucursal: Any,
        inicio: Any,
        cliente_id: Any = None,
    ) -> dict[str, Any]:
        # Paso 1: Validar identidad y permisos
        exigir_rol(usuario, ROLES_AGENDAR_CANCELAR)
        sucursal_id = _parsear_entero_positivo(sucursal, "sucursal")
        inicio_dt = _parsear_fecha_hora(inicio)

        if usuario.rol == "cliente":
            assert usuario.cliente_id is not None
            if cliente_id is not None and str(cliente_id).strip() != str(usuario.cliente_id):
                logger.warning(
                    "Se ignoró cliente_id=%r recibido para rol cliente; se usa identidad del JWT (%s).",
                    cliente_id,
                    usuario.cliente_id,
                )
            cliente_objetivo = usuario.cliente_id
        else:
            if usuario.sucursal_id != sucursal_id:
                raise ErrorAutorizacion("Solo puedes agendar citas en tu sucursal asignada.")
            if cliente_id is None:
                raise ErrorValidacion(
                    "Un farmacéutico debe indicar el parámetro 'cliente_id' para agendar la cita."
                )
            cliente_objetivo = _parsear_entero_positivo(cliente_id, "cliente_id")

        # Paso 2: Validar servicio, sucursal, horario de atención y calendario configurado
        ahora = self._ahora_gt()
        if inicio_dt <= ahora:
            raise ErrorValidacion("No se puede agendar una cita en una fecha u hora pasada.")

        with self._db.transaccion_autenticada(usuario) as cur:
            srv = self._resolver_servicio(cur, servicio)
            suc_info = self._obtener_sucursal_o_error(cur, sucursal_id)
            fin_dt = inicio_dt + timedelta(minutes=srv.duracion_min)

            horarios_servicio_sucursal = self._db.listar_horarios(
                cur,
                servicio_id=srv.servicio_id,
                sucursal_id=sucursal_id,
            )
            if not horarios_servicio_sucursal:
                raise ErrorValidacion(
                    f"El servicio '{srv.nombre}' no se ofrece en la sucursal "
                    f"{suc_info.sucursal_id} ({suc_info.sucursal_nombre})."
                )

            horarios_dia = [
                h for h in horarios_servicio_sucursal if h.dia_semana == inicio_dt.isoweekday()
            ]
            bloque_valido = self._verificar_en_horario_atencion(horarios_dia, inicio_dt, fin_dt)
            if bloque_valido is None:
                raise ErrorValidacion(
                    "El horario solicitado está fuera del horario de atención de la sucursal para ese servicio."
                )

            calendar_id = self._exigir_calendario_valido(bloque_valido.calendario_google, suc_info)

            # Paso 3: Comprobar nuevamente la disponibilidad en PostgreSQL
            ocupados_pg = self._db.obtener_bloques_ocupados(cur, sucursal_id, inicio_dt, fin_dt)
            if ocupados_pg:
                raise ErrorConflictoHorario(
                    "El horario seleccionado ya está ocupado en esa sucursal."
                )

        # Comprobar disponibilidad en Google Calendar
        ocupados_gcal = self._calendario.consultar_ocupado(
            calendar_id=calendar_id,
            sucursal_id=sucursal_id,
            inicio=inicio_dt,
            fin=fin_dt,
        )
        intervalo_solicitado = IntervaloTiempo(inicio=inicio_dt, fin=fin_dt)
        if any(intervalo_solicitado.se_traslapa_con(oc) for oc in ocupados_gcal):
            raise ErrorConflictoHorario(
                "El horario seleccionado figura ocupado en el calendario de la sucursal."
            )

        # Pasos 4-7: Insertar en PG, crear evento en Google Calendar, guardar google_event_id y confirmar
        event_id_creado: str | None = None
        try:
            with self._db.transaccion_autenticada(usuario) as cur:
                self._db.bloquear_agenda_dia(
                    cur,
                    sucursal_id=sucursal_id,
                    fecha_ordinal=inicio_dt.date().toordinal(),
                )
                cita = self._db.insertar_cita(
                    cur,
                    cliente_id=cliente_objetivo,
                    sucursal_id=sucursal_id,
                    servicio_id=srv.servicio_id,
                    servicio_nombre=srv.nombre,
                    inicio=inicio_dt,
                    fin=fin_dt,
                    creada_por=usuario.rol,
                )
                event_id_creado = self._calendario.crear_evento(
                    calendar_id=calendar_id,
                    sucursal_id=sucursal_id,
                    cita_id=cita.cita_id,
                    servicio_id=srv.servicio_id,
                    servicio_nombre=srv.nombre,
                    cliente_id=cliente_objetivo,
                    inicio=inicio_dt,
                    fin=fin_dt,
                )
                cita = self._db.guardar_evento_google_calendar(
                    cur,
                    cita_id=cita.cita_id,
                    google_event_id=event_id_creado,
                    servicio_nombre=srv.nombre,
                )
        except Exception:
            if event_id_creado is not None:
                try:
                    self._calendario.eliminar_evento(
                        calendar_id=calendar_id,
                        sucursal_id=sucursal_id,
                        event_id=event_id_creado,
                    )
                except Exception:
                    logger.exception(
                        "Error de compensación: no se pudo eliminar el evento huérfano %s en sucursal %s tras revertir PostgreSQL.",
                        event_id_creado,
                        sucursal_id,
                    )
            raise

        return {
            "mensaje": "Cita agendada correctamente.",
            "cita": cita.a_diccionario(),
        }

    def mis_citas(self, usuario: UsuarioAutenticado) -> dict[str, Any]:
        exigir_rol(usuario, ROL_CLIENTE)
        ahora = self._ahora_gt()
        with self._db.transaccion_autenticada(usuario) as cur:
            citas = self._db.listar_citas_futuras_cliente(cur, desde=ahora)

        return {
            "cliente_id": usuario.cliente_id,
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "total_citas": len(citas),
            "citas": [c.a_diccionario() for c in citas],
        }

    def cancelar_cita(self, usuario: UsuarioAutenticado, *, cita_id: Any) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_AGENDAR_CANCELAR)
        cita_id_int = _parsear_entero_positivo(cita_id, "cita_id")
        ahora = self._ahora_gt()

        evento_eliminado: tuple[int, str] | None = None
        try:
            with self._db.transaccion_autenticada(usuario) as cur:
                hallazgo = self._db.obtener_cita_para_actualizar(cur, cita_id_int)
                if hallazgo is None:
                    raise ErrorNoEncontrado(
                        "No se encontró la cita solicitada o no tienes permisos para cancelarla."
                    )

                cita, plazo_horas = hallazgo

                if cita.estado != "activa":
                    raise ErrorEstadoInvalido(
                        f"No se puede cancelar una cita que se encuentra en estado '{cita.estado}'."
                    )

                if cita.asistio is not None:
                    raise ErrorEstadoInvalido(
                        "No se puede cancelar una cita cuya asistencia ya fue registrada."
                    )

                if cita.inicio <= ahora:
                    raise ErrorPoliticaCancelacion(
                        "No se puede cancelar una cita cuya hora de inicio ya ocurrió."
                    )

                anticipacion_minima = timedelta(hours=plazo_horas)
                if (cita.inicio - ahora) < anticipacion_minima:
                    etiqueta_hora = "hora" if plazo_horas == 1 else "horas"
                    raise ErrorPoliticaCancelacion(
                        f"La cancelación de '{cita.servicio_nombre or cita.servicio_id}' "
                        f"requiere al menos {plazo_horas} {etiqueta_hora} de anticipación."
                    )

                cita_cancelada = self._db.marcar_cita_cancelada(
                    cur, cita.cita_id, servicio_nombre=cita.servicio_nombre
                )
                if cita_cancelada is None:
                    raise ErrorAutorizacion("No fue posible cancelar la cita solicitada.")

                if cita.google_event_id:
                    suc_info = self._obtener_sucursal_o_error(cur, cita.sucursal_id)
                    cal_raw = self._db.obtener_calendario_sucursal(
                        cur, cita.sucursal_id, cita.servicio_id
                    )
                    calendar_id = self._exigir_calendario_valido(cal_raw, suc_info)
                    self._calendario.eliminar_evento(
                        calendar_id=calendar_id,
                        sucursal_id=cita.sucursal_id,
                        event_id=cita.google_event_id,
                    )
                    evento_eliminado = (cita.sucursal_id, cita.google_event_id)
        except Exception:
            if evento_eliminado is not None:
                logger.error(
                    "Inconsistencia tras cancelación: se eliminó el evento %s (sucursal %s) en Google Calendar, pero falló la confirmación de PostgreSQL para la cita %s.",
                    evento_eliminado[1],
                    evento_eliminado[0],
                    cita_id_int,
                )
            raise

        return {
            "mensaje": "Cita cancelada correctamente.",
            "cita": cita_cancelada.a_diccionario(),
        }

    def agenda_sucursal(
        self,
        usuario: UsuarioAutenticado,
        *,
        sucursal: Any,
        fecha: Any,
    ) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_AGENDA_SUCURSAL)
        sucursal_id = _parsear_entero_positivo(sucursal, "sucursal")
        fecha_obj = _parsear_fecha(fecha)

        if usuario.rol == "farmaceutico" and usuario.sucursal_id != sucursal_id:
            raise ErrorAutorizacion("Solo puedes consultar la agenda de tu sucursal asignada.")

        inicio_dia = _combinar_gt(fecha_obj, time(0, 0, 0))
        fin_dia = inicio_dia + timedelta(days=1)

        with self._db.transaccion_autenticada(usuario) as cur:
            suc_info = self._obtener_sucursal_o_error(cur, sucursal_id)
            citas = self._db.listar_agenda_sucursal(
                cur,
                sucursal_id=sucursal_id,
                inicio_dia=inicio_dia,
                fin_dia=fin_dia,
            )

        resumen_estados = {
            "activa": sum(1 for c in citas if c.estado == "activa"),
            "cancelada": sum(1 for c in citas if c.estado == "cancelada"),
            "asistieron": sum(1 for c in citas if c.estado == "activa" and c.asistio is True),
            "no_asistieron": sum(1 for c in citas if c.estado == "activa" and c.asistio is False),
            "asistencia_pendiente": sum(
                1 for c in citas if c.estado == "activa" and c.asistio is None
            ),
        }

        return {
            "sucursal_id": suc_info.sucursal_id,
            "sucursal_nombre": suc_info.sucursal_nombre,
            "fecha": fecha_obj.isoformat(),
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "total_citas": len(citas),
            "resumen_estados": resumen_estados,
            "citas": [c.a_diccionario() for c in citas],
        }

    def registrar_asistencia(
        self,
        usuario: UsuarioAutenticado,
        *,
        cita_id: Any,
        asistio: Any,
    ) -> dict[str, Any]:
        exigir_rol(usuario, ROL_FARMACEUTICO)
        cita_id_int = _parsear_entero_positivo(cita_id, "cita_id")
        if not isinstance(asistio, bool):
            raise ErrorValidacion("El parámetro 'asistio' debe ser un valor booleano (true o false).")

        evento_actualizado: tuple[int, str] | None = None
        try:
            with self._db.transaccion_autenticada(usuario) as cur:
                hallazgo = self._db.obtener_cita_para_actualizar(cur, cita_id_int)
                if hallazgo is None:
                    raise ErrorNoEncontrado(
                        "No se encontró la cita solicitada dentro de tu sucursal."
                    )

                cita, _ = hallazgo

                if cita.estado != "activa":
                    raise ErrorEstadoInvalido(
                        f"No se puede registrar asistencia para una cita en estado '{cita.estado}'."
                    )

                if cita.asistio is not None:
                    raise ErrorEstadoInvalido(
                        "La asistencia de esta cita ya fue registrada previamente."
                    )

                cita_actualizada = self._db.actualizar_asistencia_cita(
                    cur,
                    cita_id=cita.cita_id,
                    asistio=asistio,
                    servicio_nombre=cita.servicio_nombre,
                )
                if cita_actualizada is None:
                    raise ErrorAutorizacion("No fue posible registrar la asistencia de la cita.")

                if cita.google_event_id:
                    suc_info = self._obtener_sucursal_o_error(cur, cita.sucursal_id)
                    cal_raw = self._db.obtener_calendario_sucursal(
                        cur, cita.sucursal_id, cita.servicio_id
                    )
                    calendar_id = self._exigir_calendario_valido(cal_raw, suc_info)
                    self._calendario.actualizar_asistencia_evento(
                        calendar_id=calendar_id,
                        sucursal_id=cita.sucursal_id,
                        event_id=cita.google_event_id,
                        cita_id=cita.cita_id,
                        servicio_nombre=cita.servicio_nombre or cita.servicio_id,
                        asistio=asistio,
                    )
                    evento_actualizado = (cita.sucursal_id, cita.google_event_id)
        except Exception:
            if evento_actualizado is not None:
                logger.error(
                    "Inconsistencia tras registro de asistencia: el evento %s (sucursal %s) se actualizó en Google Calendar, pero falló la confirmación de PostgreSQL para la cita %s.",
                    evento_actualizado[1],
                    evento_actualizado[0],
                    cita_id_int,
                )
            raise

        return {
            "mensaje": "Asistencia registrada correctamente.",
            "cita": cita_actualizada.a_diccionario(),
        }
