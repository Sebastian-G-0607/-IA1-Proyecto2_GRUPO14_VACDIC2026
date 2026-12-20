"""Modelos de dominio y excepciones controladas del servidor de citas."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from typing import Literal
from zoneinfo import ZoneInfo

ZONA_HORARIA_NOMBRE = "America/Guatemala"
ZONA_GUATEMALA = ZoneInfo(ZONA_HORARIA_NOMBRE)

RolUsuario = Literal["cliente", "farmaceutico", "gerente"]
ROLES_VALIDOS: frozenset[str] = frozenset({"cliente", "farmaceutico", "gerente"})

DIAS_SEMANA_ES: dict[int, str] = {
    1: "lunes",
    2: "martes",
    3: "miércoles",
    4: "jueves",
    5: "viernes",
    6: "sábado",
    7: "domingo",
}


def es_calendario_google_valido(calendar_id: str | None) -> bool:
    """Verifica que el identificador de Google Calendar sea real y no un marcador pendiente."""
    if not isinstance(calendar_id, str):
        return False
    limpio = calendar_id.strip()
    if not limpio:
        return False
    if limpio.upper().startswith("REEMPLAZAR_"):
        return False
    if limpio.lower() == "primary":
        return False
    return "@" in limpio


class ErrorCitas(Exception):
    """Error base seguro para exponer al cliente MCP sin detalles internos."""

    codigo: str = "ERROR_CITAS"

    def __init__(self, mensaje: str, codigo: str | None = None) -> None:
        super().__init__(mensaje)
        self.mensaje = mensaje
        if codigo is not None:
            self.codigo = codigo


class ErrorAutenticacion(ErrorCitas):
    codigo = "NO_AUTENTICADO"


class ErrorAutorizacion(ErrorCitas):
    codigo = "NO_AUTORIZADO"


class ErrorValidacion(ErrorCitas):
    codigo = "VALIDACION_INVALIDA"


class ErrorNoEncontrado(ErrorCitas):
    codigo = "NO_ENCONTRADO"


class ErrorConflictoHorario(ErrorCitas):
    codigo = "CONFLICTO_HORARIO"


class ErrorEstadoInvalido(ErrorCitas):
    codigo = "ESTADO_INVALIDO"


class ErrorPoliticaCancelacion(ErrorCitas):
    codigo = "POLITICA_CANCELACION"


class ErrorCalendario(ErrorCitas):
    codigo = "ERROR_CALENDARIO"


class ErrorBaseDatos(ErrorCitas):
    codigo = "ERROR_BASE_DATOS"


@dataclass(frozen=True, slots=True)
class UsuarioAutenticado:
    sub: str
    rol: RolUsuario
    cliente_id: int | None = None
    sucursal_id: int | None = None
    username: str = ""
    jti: str | None = None


@dataclass(frozen=True, slots=True)
class Servicio:
    servicio_id: str
    nombre: str
    duracion_min: int
    plazo_cancelacion_horas: int


@dataclass(frozen=True, slots=True)
class HorarioAtencion:
    servicio_id: str
    sucursal_id: int
    sucursal_nombre: str
    dia_semana: int
    hora_inicio: time
    hora_fin: time
    calendario_google: str


@dataclass(frozen=True, slots=True)
class SucursalInfo:
    sucursal_id: int
    sucursal_nombre: str
    calendario_google: str


@dataclass(frozen=True, slots=True)
class IntervaloTiempo:
    inicio: datetime
    fin: datetime

    def se_traslapa_con(self, otro: IntervaloTiempo) -> bool:
        return self.inicio < otro.fin and otro.inicio < self.fin


@dataclass(frozen=True, slots=True)
class Cita:
    cita_id: int
    cliente_id: int
    sucursal_id: int
    servicio_id: str
    servicio_nombre: str | None
    inicio: datetime
    fin: datetime
    estado: str
    asistio: bool | None
    google_event_id: str | None
    creada_en: datetime | None
    creada_por: str

    def a_diccionario(self) -> dict[str, object]:
        inicio_gt = self.inicio.astimezone(ZONA_GUATEMALA)
        fin_gt = self.fin.astimezone(ZONA_GUATEMALA)
        creada_gt = self.creada_en.astimezone(ZONA_GUATEMALA).isoformat() if self.creada_en else None
        return {
            "cita_id": self.cita_id,
            "cliente_id": self.cliente_id,
            "sucursal_id": self.sucursal_id,
            "servicio_id": self.servicio_id,
            "servicio_nombre": self.servicio_nombre,
            "inicio": inicio_gt.isoformat(),
            "fin": fin_gt.isoformat(),
            "estado": self.estado,
            "asistio": self.asistio,
            "google_event_id": self.google_event_id,
            "creada_en": creada_gt,
            "creada_por": self.creada_por,
            "zona_horaria": ZONA_HORARIA_NOMBRE,
        }
