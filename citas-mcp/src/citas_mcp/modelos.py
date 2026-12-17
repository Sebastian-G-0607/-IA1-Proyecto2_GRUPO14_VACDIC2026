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
    id: int
    nombre: str
    descripcion: str | None
    duracion_minutos: int


@dataclass(frozen=True, slots=True)
class HorarioAtencion:
    id: int
    servicio_id: int
    sucursal_id: int
    dia_semana: int
    hora_inicio: time
    hora_fin: time


@dataclass(frozen=True, slots=True)
class IntervaloTiempo:
    inicio: datetime
    fin: datetime

    def se_traslapa_con(self, otro: IntervaloTiempo) -> bool:
        return self.inicio < otro.fin and otro.inicio < self.fin


@dataclass(frozen=True, slots=True)
class Cita:
    id: int
    cliente_id: int
    servicio_id: int
    servicio_nombre: str | None
    sucursal_id: int
    fecha_inicio: datetime
    fecha_fin: datetime
    estado: str
    asistencia: bool | None
    google_calendar_event_id: str | None

    def a_diccionario(self) -> dict[str, object]:
        inicio_gt = self.fecha_inicio.astimezone(ZONA_GUATEMALA)
        fin_gt = self.fecha_fin.astimezone(ZONA_GUATEMALA)
        return {
            "id": self.id,
            "cliente_id": self.cliente_id,
            "servicio_id": self.servicio_id,
            "servicio_nombre": self.servicio_nombre,
            "sucursal_id": self.sucursal_id,
            "fecha_inicio": inicio_gt.isoformat(),
            "fecha_fin": fin_gt.isoformat(),
            "estado": self.estado,
            "asistencia": self.asistencia,
            "google_calendar_event_id": self.google_calendar_event_id,
            "zona_horaria": ZONA_HORARIA_NOMBRE,
        }
