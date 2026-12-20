"""Calendario en memoria para pruebas automatizadas sin credenciales reales de Google."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime

from citas_mcp.modelos import (
    ZONA_GUATEMALA,
    ErrorCalendario,
    IntervaloTiempo,
    es_calendario_google_valido,
)


@dataclass
class EventoSimulado:
    event_id: str
    calendar_id: str
    sucursal_id: int
    cita_id: int
    servicio_id: str
    servicio_nombre: str
    cliente_id: int
    inicio: datetime
    fin: datetime
    private_properties: dict[str, str] = field(default_factory=dict)
    summary: str = ""


class CalendarioSimulado:
    """Implementa ClienteCalendario en memoria con soporte de fallos inyectados y concurrencia."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self.eventos: dict[str, EventoSimulado] = {}
        self.bloques_externos: dict[str, list[IntervaloTiempo]] = {}
        self.eventos_eliminados: list[tuple[str, int, str]] = []
        self.fallar_en_freebusy: bool = False
        self.fallar_en_crear: bool = False
        self.fallar_en_eliminar: bool = False
        self.fallar_en_actualizar: bool = False

    def agregar_bloque_externo(self, calendar_id: str, inicio: datetime, fin: datetime) -> None:
        with self._lock:
            self.bloques_externos.setdefault(calendar_id, []).append(
                IntervaloTiempo(
                    inicio=inicio.astimezone(ZONA_GUATEMALA),
                    fin=fin.astimezone(ZONA_GUATEMALA),
                )
            )

    @staticmethod
    def _validar_cal(calendar_id: str, sucursal_id: int) -> str:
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
        cal_id = self._validar_cal(calendar_id, sucursal_id)
        if self.fallar_en_freebusy:
            raise ErrorCalendario("Fallo simulado consultando freebusy en Google Calendar.")

        ventana = IntervaloTiempo(
            inicio=inicio.astimezone(ZONA_GUATEMALA),
            fin=fin.astimezone(ZONA_GUATEMALA),
        )
        ocupados: list[IntervaloTiempo] = []
        with self._lock:
            for bloque in self.bloques_externos.get(cal_id, []):
                if ventana.se_traslapa_con(bloque):
                    ocupados.append(bloque)
            for evento in self.eventos.values():
                if evento.calendar_id == cal_id:
                    iv = IntervaloTiempo(inicio=evento.inicio, fin=evento.fin)
                    if ventana.se_traslapa_con(iv):
                        ocupados.append(iv)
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
        cal_id = self._validar_cal(calendar_id, sucursal_id)
        if self.fallar_en_crear:
            raise ErrorCalendario("Fallo simulado al crear evento en Google Calendar.")

        with self._lock:
            self._seq += 1
            event_id = f"gcal_fake_evt_{self._seq}"
            self.eventos[event_id] = EventoSimulado(
                event_id=event_id,
                calendar_id=cal_id,
                sucursal_id=sucursal_id,
                cita_id=cita_id,
                servicio_id=servicio_id,
                servicio_nombre=servicio_nombre,
                cliente_id=cliente_id,
                inicio=inicio.astimezone(ZONA_GUATEMALA),
                fin=fin.astimezone(ZONA_GUATEMALA),
                private_properties={
                    "cita_id": str(cita_id),
                    "servicio_id": servicio_id,
                    "sucursal_id": str(sucursal_id),
                    "estado": "activa",
                },
                summary=f"Cita Robotín: {servicio_nombre}",
            )
            return event_id

    def eliminar_evento(
        self,
        *,
        calendar_id: str,
        sucursal_id: int,
        event_id: str,
    ) -> None:
        cal_id = self._validar_cal(calendar_id, sucursal_id)
        if self.fallar_en_eliminar:
            raise ErrorCalendario("Fallo simulado al eliminar evento en Google Calendar.")

        with self._lock:
            self.eventos.pop(event_id, None)
            self.eventos_eliminados.append((cal_id, sucursal_id, event_id))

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
        self._validar_cal(calendar_id, sucursal_id)
        if self.fallar_en_actualizar:
            raise ErrorCalendario("Fallo simulado al actualizar asistencia en Google Calendar.")

        with self._lock:
            evento = self.eventos.get(event_id)
            if evento is not None:
                etiqueta = "Asistió" if asistio else "No asistió"
                evento.summary = f"[{etiqueta}] Cita Robotín: {servicio_nombre}"
                evento.private_properties.update(
                    {
                        "cita_id": str(cita_id),
                        "sucursal_id": str(sucursal_id),
                        "estado": "activa",
                        "asistio": "true" if asistio else "false",
                    }
                )
