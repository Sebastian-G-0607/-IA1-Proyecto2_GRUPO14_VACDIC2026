"""Integración con Google Calendar API mediante cuenta de servicio."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from typing import Any, Protocol

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from citas_mcp.modelos import (
    ZONA_GUATEMALA,
    ZONA_HORARIA_NOMBRE,
    ErrorCalendario,
    IntervaloTiempo,
    es_calendario_google_valido,
)

logger = logging.getLogger(__name__)

SCOPES_CALENDAR = ("https://www.googleapis.com/auth/calendar",)


class ClienteCalendario(Protocol):
    """Contrato de integración con Google Calendar utilizando el calendar_id de agenda.horario_atencion."""

    def consultar_ocupado(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> list[IntervaloTiempo]: ...

    def crear_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        cita_id: int,
        servicio_id: str,
        servicio_nombre: str,
        cliente_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> str: ...

    def eliminar_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        event_id: str,
    ) -> None: ...

    def actualizar_asistencia_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        event_id: str,
        cita_id: int,
        servicio_nombre: str,
        asistio: bool,
    ) -> None: ...


class GoogleCalendarClient:
    """Cliente oficial de Google Calendar v3 autenticado por cuenta de servicio."""

    def __init__(
        self,
        *,
        credentials_path: str | None = None,
        credentials_json: str | None = None,
    ) -> None:
        self._credentials_path = credentials_path
        self._credentials_json = credentials_json
        self._credentials: service_account.Credentials | None = None
        self._local = threading.local()

    def _obtener_credenciales(self) -> service_account.Credentials:
        if self._credentials is not None:
            return self._credentials

        if self._credentials_path:
            self._credentials = service_account.Credentials.from_service_account_file(
                self._credentials_path,
                scopes=SCOPES_CALENDAR,
            )
            return self._credentials

        if self._credentials_json:
            try:
                info = json.loads(self._credentials_json)
            except json.JSONDecodeError as exc:
                raise ErrorCalendario(
                    "Las credenciales JSON de Google Calendar no tienen un formato válido."
                ) from exc
            self._credentials = service_account.Credentials.from_service_account_info(
                info,
                scopes=SCOPES_CALENDAR,
            )
            return self._credentials

        raise ErrorCalendario(
            "Google Calendar no está configurado: defina GOOGLE_CALENDAR_CREDENTIALS_PATH "
            "o GOOGLE_CALENDAR_CREDENTIALS_JSON."
        )

    def _servicio_hilo(self) -> Any:
        servicio = getattr(self._local, "service", None)
        if servicio is None:
            creds = self._obtener_credenciales()
            servicio = build("calendar", "v3", credentials=creds, cache_discovery=False)
            self._local.service = servicio
        return servicio

    @staticmethod
    def _validar_calendar_id(calendar_id: str, sucursal_id: int) -> str:
        if not es_calendario_google_valido(calendar_id):
            raise ErrorCalendario(
                f"La sucursal {sucursal_id} no tiene un calendario válido configurado en Google Calendar."
            )
        return calendar_id.strip()

    def consultar_ocupado(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> list[IntervaloTiempo]:
        cal_id = self._validar_calendar_id(calendar_id, sucursal_id)
        cuerpo = {
            "timeMin": inicio.astimezone(ZONA_GUATEMALA).isoformat(),
            "timeMax": fin.astimezone(ZONA_GUATEMALA).isoformat(),
            "timeZone": ZONA_HORARIA_NOMBRE,
            "items": [{"id": cal_id}],
        }
        try:
            respuesta = self._servicio_hilo().freebusy().query(body=cuerpo).execute()
        except HttpError as exc:
            logger.error("Error HTTP consultando freebusy para sucursal %s: %s", sucursal_id, exc.status_code)
            raise ErrorCalendario("No fue posible consultar la disponibilidad en Google Calendar.") from exc
        except ErrorCalendario:
            raise
        except Exception as exc:
            logger.error("Error inesperado consultando freebusy para sucursal %s: %s", sucursal_id, type(exc).__name__)
            raise ErrorCalendario("No fue posible consultar la disponibilidad en Google Calendar.") from exc

        datos_cal = respuesta.get("calendars", {}).get(cal_id, {})
        if datos_cal.get("errors"):
            logger.error("Errores de freebusy en calendario de sucursal %s: %s", sucursal_id, datos_cal["errors"])
            raise ErrorCalendario("El calendario configurado para la sucursal no es accesible.")

        ocupados: list[IntervaloTiempo] = []
        for bloque in datos_cal.get("busy", []):
            inicio_b = datetime.fromisoformat(bloque["start"]).astimezone(ZONA_GUATEMALA)
            fin_b = datetime.fromisoformat(bloque["end"]).astimezone(ZONA_GUATEMALA)
            if fin_b > inicio_b:
                ocupados.append(IntervaloTiempo(inicio=inicio_b, fin=fin_b))
        return ocupados

    def crear_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        cita_id: int,
        servicio_id: str,
        servicio_nombre: str,
        cliente_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> str:
        cal_id = self._validar_calendar_id(calendar_id, sucursal_id)
        inicio_gt = inicio.astimezone(ZONA_GUATEMALA)
        fin_gt = fin.astimezone(ZONA_GUATEMALA)
        evento = {
            "summary": f"Cita Robotín: {servicio_nombre}",
            "description": (
                f"Cita #{cita_id}\n"
                f"Servicio: {servicio_nombre} ({servicio_id})\n"
                f"Sucursal: {sucursal_id}\n"
                f"Cliente ID: {cliente_id}\n"
                f"Estado: activa"
            ),
            "start": {
                "dateTime": inicio_gt.isoformat(),
                "timeZone": ZONA_HORARIA_NOMBRE,
            },
            "end": {
                "dateTime": fin_gt.isoformat(),
                "timeZone": ZONA_HORARIA_NOMBRE,
            },
            "extendedProperties": {
                "private": {
                    "cita_id": str(cita_id),
                    "servicio_id": servicio_id,
                    "sucursal_id": str(sucursal_id),
                    "estado": "activa",
                }
            },
        }
        try:
            creado = (
                self._servicio_hilo()
                .events()
                .insert(calendarId=cal_id, body=evento)
                .execute()
            )
        except HttpError as exc:
            logger.error("Error HTTP creando evento en Google Calendar (sucursal %s): %s", sucursal_id, exc.status_code)
            raise ErrorCalendario("No fue posible crear el evento en Google Calendar.") from exc
        except ErrorCalendario:
            raise
        except Exception as exc:
            logger.error("Error inesperado creando evento en Google Calendar: %s", type(exc).__name__)
            raise ErrorCalendario("No fue posible crear el evento en Google Calendar.") from exc

        event_id = creado.get("id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise ErrorCalendario("Google Calendar no devolvió un identificador de evento válido.")
        return event_id.strip()

    def eliminar_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        event_id: str,
    ) -> None:
        cal_id = self._validar_calendar_id(calendar_id, sucursal_id)
        try:
            self._servicio_hilo().events().delete(calendarId=cal_id, eventId=event_id).execute()
        except HttpError as exc:
            if exc.status_code in (404, 410):
                logger.warning(
                    "Evento %s ya no existía en Google Calendar para sucursal %s",
                    event_id,
                    sucursal_id,
                )
                return
            logger.error("Error HTTP eliminando evento en Google Calendar: %s", exc.status_code)
            raise ErrorCalendario("No fue posible eliminar el evento en Google Calendar.") from exc
        except ErrorCalendario:
            raise
        except Exception as exc:
            logger.error("Error inesperado eliminando evento en Google Calendar: %s", type(exc).__name__)
            raise ErrorCalendario("No fue posible eliminar el evento en Google Calendar.") from exc

    def actualizar_asistencia_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        event_id: str,
        cita_id: int,
        servicio_nombre: str,
        asistio: bool,
    ) -> None:
        cal_id = self._validar_calendar_id(calendar_id, sucursal_id)
        etiqueta = "Asistió" if asistio else "No asistió"
        cuerpo = {
            "summary": f"[{etiqueta}] Cita Robotín: {servicio_nombre}",
            "extendedProperties": {
                "private": {
                    "cita_id": str(cita_id),
                    "sucursal_id": str(sucursal_id),
                    "estado": "activa",
                    "asistio": "true" if asistio else "false",
                }
            },
        }
        try:
            (
                self._servicio_hilo()
                .events()
                .patch(calendarId=cal_id, eventId=event_id, body=cuerpo)
                .execute()
            )
        except HttpError as exc:
            logger.error("Error HTTP actualizando asistencia en Google Calendar: %s", exc.status_code)
            raise ErrorCalendario("No fue posible actualizar la asistencia en Google Calendar.") from exc
        except ErrorCalendario:
            raise
        except Exception as exc:
            logger.error("Error inesperado actualizando asistencia en Google Calendar: %s", type(exc).__name__)
            raise ErrorCalendario("No fue posible actualizar la asistencia en Google Calendar.") from exc
