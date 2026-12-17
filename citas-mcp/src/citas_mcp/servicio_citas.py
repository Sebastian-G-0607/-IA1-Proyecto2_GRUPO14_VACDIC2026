"""Lógica de negocio de citas, disponibilidad, validaciones y consistencia."""

from __future__ import annotations

import logging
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
    ErrorConflictoHorario,
    ErrorEstadoInvalido,
    ErrorNoEncontrado,
    ErrorPoliticaCancelacion,
    ErrorValidacion,
    HorarioAtencion,
    IntervaloTiempo,
    Servicio,
    UsuarioAutenticado,
)

logger = logging.getLogger(__name__)

ROLES_LECTURA_CATALOGO = frozenset({"cliente", "farmaceutico", "gerente"})
ROLES_AGENDAR_CANCELAR = frozenset({"cliente", "farmaceutico"})
ROLES_AGENDA_SUCURSAL = frozenset({"farmaceutico", "gerente"})
ROL_CLIENTE = frozenset({"cliente"})
ROL_FARMACEUTICO = frozenset({"farmaceutico"})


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
        horas_minimas_cancelacion: int = 2,
        reloj: Callable[[], datetime] | None = None,
    ) -> None:
        self._db = db
        self._calendario = calendario
        self._horas_minimas_cancelacion = horas_minimas_cancelacion
        self._reloj = reloj or (lambda: datetime.now(ZONA_GUATEMALA))

    def _ahora_gt(self) -> datetime:
        ahora = self._reloj()
        if ahora.tzinfo is None:
            return ahora.replace(tzinfo=ZONA_GUATEMALA)
        return ahora.astimezone(ZONA_GUATEMALA)

    def _resolver_servicio(self, cur: Any, servicio_ref: Any) -> Servicio:
        if isinstance(servicio_ref, bool) or servicio_ref is None:
            raise ErrorValidacion("Debes indicar un identificador o nombre válido de servicio.")

        servicio: Servicio | None = None
        if isinstance(servicio_ref, int):
            if servicio_ref <= 0:
                raise ErrorValidacion("El identificador del servicio debe ser un entero positivo.")
            servicio = self._db.buscar_servicio_por_id(cur, servicio_ref)
        elif isinstance(servicio_ref, str):
            limpio = servicio_ref.strip()
            if not limpio:
                raise ErrorValidacion("El servicio no puede estar vacío.")
            if limpio.isdigit():
                servicio_id = int(limpio)
                if servicio_id <= 0:
                    raise ErrorValidacion("El identificador del servicio debe ser un entero positivo.")
                servicio = self._db.buscar_servicio_por_id(cur, servicio_id)
            else:
                servicio = self._db.buscar_servicio_por_nombre(cur, limpio)
        else:
            raise ErrorValidacion("El parámetro 'servicio' debe ser un identificador numérico o un nombre.")

        if servicio is None:
            raise ErrorNoEncontrado(f"No existe el servicio solicitado ({servicio_ref}).")
        return servicio

    def _validar_sucursal_existente(self, cur: Any, sucursal_id: int) -> None:
        if not self._db.existe_sucursal_en_horarios(cur, sucursal_id):
            raise ErrorNoEncontrado(f"La sucursal {sucursal_id} no existe o no tiene horarios registrados.")

    def _verificar_en_horario_atencion(
        self,
        horarios: list[HorarioAtencion],
        inicio: datetime,
        fin: datetime,
    ) -> bool:
        if inicio.date() != fin.date():
            return False
        hora_inicio = inicio.timetz().replace(tzinfo=None)
        hora_fin = fin.timetz().replace(tzinfo=None)
        for bloque in horarios:
            if bloque.hora_inicio <= hora_inicio and hora_fin <= bloque.hora_fin:
                return True
        return False

    def obtener_politica_cancelacion(self, usuario: UsuarioAutenticado) -> dict[str, Any]:
        exigir_rol(usuario, ROLES_LECTURA_CATALOGO)
        return {
            "horas_minimas_anticipacion": self._horas_minimas_cancelacion,
            "zona_horaria": ZONA_HORARIA_NOMBRE,
            "estados_cancelables": ["programada"],
            "roles_permitidos": ["cliente", "farmaceutico"],
            "reglas": [
                (
                    f"Una cita solo puede cancelarse con al menos {self._horas_minimas_cancelacion} "
                    "horas de anticipación respecto a su hora de inicio."
                ),
                "Solo pueden cancelarse citas en estado 'programada'.",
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

        horarios_por_servicio: dict[int, list[HorarioAtencion]] = {}
        for horario in horarios:
            horarios_por_servicio.setdefault(horario.servicio_id, []).append(horario)

        resultado_servicios: list[dict[str, Any]] = []
        for srv in servicios:
            bloques = horarios_por_servicio.get(srv.id, [])
            sucursales = sorted({b.sucursal_id for b in bloques})
            item: dict[str, Any] = {
                "id": srv.id,
                "nombre": srv.nombre,
                "descripcion": srv.descripcion,
                "duracion_minutos": srv.duracion_minutos,
                "sucursales": sucursales,
            }
            if incluir_horarios:
                item["horarios_atencion"] = [
                    {
                        "sucursal_id": b.sucursal_id,
                        "dia_semana": b.dia_semana,
                        "dia_nombre": DIAS_SEMANA_ES.get(b.dia_semana, str(b.dia_semana)),
                        "hora_inicio": b.hora_inicio.strftime("%H:%M"),
                        "hora_fin": b.hora_fin.strftime("%H:%M"),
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
            self._validar_sucursal_existente(cur, sucursal_id)
            horarios = self._db.listar_horarios(
                cur,
                servicio_id=srv.id,
                sucursal_id=sucursal_id,
                dia_semana=fecha_obj.isoweekday(),
            )
            if not horarios:
                return {
                    "servicio": {
                        "id": srv.id,
                        "nombre": srv.nombre,
                        "duracion_minutos": srv.duracion_minutos,
                    },
                    "sucursal_id": sucursal_id,
                    "fecha": fecha_obj.isoformat(),
                    "zona_horaria": ZONA_HORARIA_NOMBRE,
                    "espacios_disponibles": [],
                    "total_disponibles": 0,
                    "mensaje": "No hay horario de atención configurado para este servicio en la sucursal y fecha indicadas.",
                }

            ventana_inicio = _combinar_gt(fecha_obj, min(h.hora_inicio for h in horarios))
            ventana_fin = _combinar_gt(fecha_obj, max(h.hora_fin for h in horarios))
            ocupados_pg = self._db.obtener_bloques_ocupados(
                cur, sucursal_id, ventana_inicio, ventana_fin
            )

        ocupados_gcal = self._calendario.consultar_ocupado(sucursal_id, ventana_inicio, ventana_fin)
        ocupados = [*ocupados_pg, *ocupados_gcal]

        paso = timedelta(minutes=srv.duracion_minutos)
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
                "id": srv.id,
                "nombre": srv.nombre,
                "duracion_minutos": srv.duracion_minutos,
            },
            "sucursal_id": sucursal_id,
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
            # Farmacéutico: restringido estrictamente a su sucursal y requiere cliente_id válido
            if usuario.sucursal_id != sucursal_id:
                raise ErrorAutorizacion(
                    "Solo puedes agendar citas en tu sucursal asignada."
                )
            if cliente_id is None:
                raise ErrorValidacion(
                    "Un farmacéutico debe indicar el parámetro 'cliente_id' para agendar la cita."
                )
            cliente_objetivo = _parsear_entero_positivo(cliente_id, "cliente_id")

        # Paso 2: Validar servicio, sucursal, fecha y horario de atención
        ahora = self._ahora_gt()
        if inicio_dt <= ahora:
            raise ErrorValidacion("No se puede agendar una cita en una fecha u hora pasada.")

        if not self._calendario.tiene_sucursal(sucursal_id):
            raise ErrorValidacion(
                f"La sucursal {sucursal_id} no tiene un calendario configurado para registrar citas."
            )

        with self._db.transaccion_autenticada(usuario) as cur:
            srv = self._resolver_servicio(cur, servicio)
            self._validar_sucursal_existente(cur, sucursal_id)
            fin_dt = inicio_dt + timedelta(minutes=srv.duracion_minutos)
            horarios = self._db.listar_horarios(
                cur,
                servicio_id=srv.id,
                sucursal_id=sucursal_id,
                dia_semana=inicio_dt.isoweekday(),
            )
            if not self._verificar_en_horario_atencion(horarios, inicio_dt, fin_dt):
                raise ErrorValidacion(
                    "El horario solicitado está fuera del horario de atención de la sucursal para ese servicio."
                )

            # Paso 3: Comprobar nuevamente la disponibilidad (PostgreSQL y Google Calendar)
            ocupados_pg = self._db.obtener_bloques_ocupados(cur, sucursal_id, inicio_dt, fin_dt)
            if ocupados_pg:
                raise ErrorConflictoHorario(
                    "El horario seleccionado ya está ocupado en esa sucursal."
                )

        ocupados_gcal = self._calendario.consultar_ocupado(sucursal_id, inicio_dt, fin_dt)
        intervalo_solicitado = IntervaloTiempo(inicio=inicio_dt, fin=fin_dt)
        if any(intervalo_solicitado.se_traslapa_con(oc) for oc in ocupados_gcal):
            raise ErrorConflictoHorario(
                "El horario seleccionado figura ocupado en el calendario de la sucursal."
            )

        # Pasos 4-7: Insertar en PG, crear evento en Google Calendar, guardar event_id y confirmar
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
                    servicio_id=srv.id,
                    servicio_nombre=srv.nombre,
                    sucursal_id=sucursal_id,
                    fecha_inicio=inicio_dt,
                    fecha_fin=fin_dt,
                )
                event_id_creado = self._calendario.crear_evento(
                    sucursal_id=sucursal_id,
                    cita_id=cita.id,
                    servicio_nombre=srv.nombre,
                    cliente_id=cliente_objetivo,
                    inicio=inicio_dt,
                    fin=fin_dt,
                )
                cita = self._db.guardar_evento_google_calendar(
                    cur,
                    cita_id=cita.id,
                    event_id=event_id_creado,
                    servicio_nombre=srv.nombre,
                )
        except Exception:
            # Compensación: si Google Calendar creó el evento pero falló guardar o confirmar en PG
            if event_id_creado is not None:
                try:
                    self._calendario.eliminar_evento(sucursal_id, event_id_creado)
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
                cita = self._db.obtener_cita_para_actualizar(cur, cita_id_int)
                if cita is None:
                    raise ErrorNoEncontrado(
                        "No se encontró la cita solicitada o no tienes permisos para cancelarla."
                    )

                if cita.estado != "programada":
                    raise ErrorEstadoInvalido(
                        f"No se puede cancelar una cita que se encuentra en estado '{cita.estado}'."
                    )

                if cita.fecha_inicio <= ahora:
                    raise ErrorPoliticaCancelacion(
                        "No se puede cancelar una cita cuya hora de inicio ya ocurrió."
                    )

                anticipacion_minima = timedelta(hours=self._horas_minimas_cancelacion)
                if (cita.fecha_inicio - ahora) < anticipacion_minima:
                    raise ErrorPoliticaCancelacion(
                        f"La cancelación requiere al menos {self._horas_minimas_cancelacion} horas de anticipación."
                    )

                cita_cancelada = self._db.marcar_cita_cancelada(
                    cur, cita.id, servicio_nombre=cita.servicio_nombre
                )
                if cita_cancelada is None:
                    raise ErrorAutorizacion("No fue posible cancelar la cita solicitada.")

                if cita.google_calendar_event_id:
                    self._calendario.eliminar_evento(cita.sucursal_id, cita.google_calendar_event_id)
                    evento_eliminado = (cita.sucursal_id, cita.google_calendar_event_id)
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
            self._validar_sucursal_existente(cur, sucursal_id)
            citas = self._db.listar_agenda_sucursal(
                cur,
                sucursal_id=sucursal_id,
                inicio_dia=inicio_dia,
                fin_dia=fin_dia,
            )

        resumen_estados = {
            "programada": sum(1 for c in citas if c.estado == "programada"),
            "completada": sum(1 for c in citas if c.estado == "completada"),
            "cancelada": sum(1 for c in citas if c.estado == "cancelada"),
            "no_asistio": sum(1 for c in citas if c.estado == "no_asistio"),
        }

        return {
            "sucursal_id": sucursal_id,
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
                cita = self._db.obtener_cita_para_actualizar(cur, cita_id_int)
                if cita is None:
                    raise ErrorNoEncontrado(
                        "No se encontró la cita solicitada dentro de tu sucursal."
                    )

                if cita.estado != "programada":
                    raise ErrorEstadoInvalido(
                        f"No se puede registrar asistencia para una cita en estado '{cita.estado}'."
                    )

                cita_actualizada = self._db.actualizar_asistencia_cita(
                    cur,
                    cita_id=cita.id,
                    asistio=asistio,
                    servicio_nombre=cita.servicio_nombre,
                )
                if cita_actualizada is None:
                    raise ErrorAutorizacion("No fue posible registrar la asistencia de la cita.")

                if cita.google_calendar_event_id:
                    self._calendario.actualizar_asistencia_evento(
                        sucursal_id=cita.sucursal_id,
                        event_id=cita.google_calendar_event_id,
                        cita_id=cita.id,
                        servicio_nombre=cita.servicio_nombre or f"Servicio {cita.servicio_id}",
                        asistio=asistio,
                    )
                    evento_actualizado = (cita.sucursal_id, cita.google_calendar_event_id)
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
