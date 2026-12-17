"""Calendario en memoria para pruebas automatizadas sin credenciales reales de Google."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime

from citas_mcp.modelos import ZONA_GUATEMALA, ErrorCalendario, ErrorValidacion, IntervaloTiempo


@dataclass
class EventoSimulado:
    event_id: str
    sucursal_id: int
    cita_id: int
    servicio_nombre: str
    cliente_id: int
    inicio: datetime
    fin: datetime
    private_properties: dict[str, str] = field(default_factory=dict)
    summary: str = ""


class CalendarioSimulado:
    """Implementa ClienteCalendario en memoria con soporte de fallos inyectados y concurrencia."""

    def __init__(self, sucursales: set[int] | None = None) -> None:
        self._sucursales = set(sucursales or {1, 2})
        self._lock = threading.Lock()
        self._seq = 0
        self.eventos: dict[str, EventoSimulado] = {}
        self.bloques_externos: dict[int, list[IntervaloTiempo]] = {}
        self.eventos_eliminados: list[tuple[int, str]] = []
        self.fallar_en_freebusy: bool = False
        self.fallar_en_crear: bool = False
        self.fallar_en_eliminar: bool = False
        self.fallar_en_actualizar: bool = False

    def agregar_bloque_externo(self, sucursal_id: int, inicio: datetime, fin: datetime) -> None:
        with self._lock:
            self.bloques_externos.setdefault(sucursal_id, []).append(
                IntervaloTiempo(
                    inicio=inicio.astimezone(ZONA_GUATEMALA),
                    fin=fin.astimezone(ZONA_GUATEMALA),
                )
            )

    def tiene_sucursal(self, sucursal_id: int) -> bool:
        return sucursal_id in self._sucursales

    def sucursales_configuradas(self) -> list[int]:
        return sorted(self._sucursales)

    def consultar_ocupado(
        self, sucursal_id: int, inicio: datetime, fin: datetime
    ) -> list[IntervaloTiempo]:
        if sucursal_id not in self._sucursales:
            raise ErrorValidacion(f"La sucursal {sucursal_id} no tiene calendario configurado.")
        if self.fallar_en_freebusy:
            raise ErrorCalendario("Fallo simulado consultando freebusy en Google Calendar.")

        ventana = IntervaloTiempo(
            inicio=inicio.astimezone(ZONA_GUATEMALA),
            fin=fin.astimezone(ZONA_GUATEMALA),
        )
        ocupados: list[IntervaloTiempo] = []
        with self._lock:
            for bloque in self.bloques_externos.get(sucursal_id, []):
                if ventana.se_traslapa_con(bloque):
                    ocupados.append(bloque)
            for evento in self.eventos.values():
                if evento.sucursal_id == sucursal_id:
                    iv = IntervaloTiempo(inicio=evento.inicio, fin=evento.fin)
                    if ventana.se_traslapa_con(iv):
                        ocupados.append(iv)
        return ocupados

    def crear_evento(
        self,
        *,
        sucursal_id: int,
        cita_id: int,
        servicio_nombre: str,
        cliente_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> str:
        if sucursal_id not in self._sucursales:
            raise ErrorValidacion(f"La sucursal {sucursal_id} no tiene calendario configurado.")
        if self.fallar_en_crear:
            raise ErrorCalendario("Fallo simulado al crear evento en Google Calendar.")

        with self._lock:
            self._seq += 1
            event_id = f"gcal_fake_evt_{self._seq}"
            self.eventos[event_id] = EventoSimulado(
                event_id=event_id,
                sucursal_id=sucursal_id,
                cita_id=cita_id,
                servicio_nombre=servicio_nombre,
                cliente_id=cliente_id,
                inicio=inicio.astimezone(ZONA_GUATEMALA),
                fin=fin.astimezone(ZONA_GUATEMALA),
                private_properties={
                    "cita_id": str(cita_id),
                    "sucursal_id": str(sucursal_id),
                    "estado": "programada",
                },
                summary=f"Cita Robotín: {servicio_nombre}",
            )
            return event_id

    def eliminar_evento(self, sucursal_id: int, event_id: str) -> None:
        if sucursal_id not in self._sucursales:
            raise ErrorValidacion(f"La sucursal {sucursal_id} no tiene calendario configurado.")
        if self.fallar_en_eliminar:
            raise ErrorCalendario("Fallo simulado al eliminar evento en Google Calendar.")

        with self._lock:
            self.eventos.pop(event_id, None)
            self.eventos_eliminados.append((sucursal_id, event_id))

    def actualizar_asistencia_evento(
        self,
        *,
        sucursal_id: int,
        event_id: str,
        cita_id: int,
        servicio_nombre: str,
        asistio: bool,
    ) -> None:
        if sucursal_id not in self._sucursales:
            raise ErrorValidacion(f"La sucursal {sucursal_id} no tiene calendario configurado.")
        if self.fallar_en_actualizar:
            raise ErrorCalendario("Fallo simulado al actualizar asistencia en Google Calendar.")

        with self._lock:
            evento = self.eventos.get(event_id)
            if evento is not None:
                estado = "completada" if asistio else "no_asistio"
                etiqueta = "Completada" if asistio else "No asistió"
                evento.summary = f"[{etiqueta}] Cita Robotín: {servicio_nombre}"
                evento.private_properties.update(
                    {
                        "cita_id": str(cita_id),
                        "sucursal_id": str(sucursal_id),
                        "estado": estado,
                        "asistencia": "asistio" if asistio else "no_asistio",
                    }
                )
