"""Acceso a PostgreSQL usando el rol robotin_citas y contexto RLS por transacción."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import psycopg
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from citas_mcp.modelos import (
    Cita,
    ErrorAutorizacion,
    ErrorBaseDatos,
    ErrorCitas,
    ErrorConflictoHorario,
    ErrorValidacion,
    HorarioAtencion,
    IntervaloTiempo,
    Servicio,
    SucursalInfo,
    UsuarioAutenticado,
)

logger = logging.getLogger(__name__)


def _mapear_error_pg(exc: psycopg.Error) -> ErrorCitas:
    if isinstance(
        exc,
        (pg_errors.ExclusionViolation, pg_errors.DeadlockDetected, pg_errors.SerializationFailure),
    ):
        return ErrorConflictoHorario("El horario seleccionado ya está ocupado en esa sucursal.")
    if isinstance(exc, pg_errors.InsufficientPrivilege):
        return ErrorAutorizacion("No cuentas con permisos para ejecutar esta operación.")
    if isinstance(exc, pg_errors.ForeignKeyViolation):
        return ErrorValidacion("El servicio o referencia especificada no existe.")
    if isinstance(exc, pg_errors.CheckViolation):
        return ErrorValidacion("Los datos proporcionados no cumplen las restricciones de integridad.")
    if isinstance(exc, pg_errors.UniqueViolation):
        return ErrorConflictoHorario("Ya existe un registro conflictivo con esos identificadores.")
    logger.error("Error de PostgreSQL (%s): %s", type(exc).__name__, exc.sqlstate)
    return ErrorBaseDatos("Error al procesar la operación en la base de datos de citas.")


def _fila_a_cita(fila: dict[str, Any], servicio_nombre: str | None = None) -> Cita:
    return Cita(
        cita_id=int(fila["cita_id"]),
        cliente_id=int(fila["cliente_id"]),
        sucursal_id=int(fila["sucursal_id"]),
        servicio_id=str(fila["servicio_id"]),
        servicio_nombre=fila.get("servicio_nombre", servicio_nombre),
        inicio=fila["inicio"],
        fin=fila["fin"],
        estado=str(fila["estado"]),
        asistio=fila["asistio"],
        google_event_id=fila["google_event_id"],
        creada_en=fila.get("creada_en"),
        creada_por=str(fila["creada_por"]),
    )


class BaseDatosCitas:
    """Administra conexiones y consultas parametrizadas a PostgreSQL (esquema agenda) bajo RLS."""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 10) -> None:
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=min_size,
            max_size=max_size,
            open=True,
            kwargs={"autocommit": False, "row_factory": dict_row},
        )

    def cerrar(self) -> None:
        self._pool.close()

    @contextmanager
    def transaccion_autenticada(
        self, usuario: UsuarioAutenticado
    ) -> Iterator[psycopg.Cursor[dict[str, Any]]]:
        """Abre una transacción y aplica variables locales RLS según el JWT validado."""
        try:
            with self._pool.connection() as conn:
                try:
                    with conn.cursor(row_factory=dict_row) as cur:
                        cur.execute("SELECT set_config('app.rol', %s, true)", (usuario.rol,))
                        cur.execute(
                            "SELECT set_config('app.cliente_id', %s, true)",
                            (str(usuario.cliente_id) if usuario.cliente_id is not None else "",),
                        )
                        cur.execute(
                            "SELECT set_config('app.sucursal_id', %s, true)",
                            (str(usuario.sucursal_id) if usuario.sucursal_id is not None else "",),
                        )
                        yield cur
                    conn.commit()
                except ErrorCitas:
                    conn.rollback()
                    raise
                except psycopg.Error as exc:
                    conn.rollback()
                    raise _mapear_error_pg(exc) from exc
                except Exception:
                    conn.rollback()
                    raise
        except ErrorCitas:
            raise
        except psycopg.Error as exc:
            raise _mapear_error_pg(exc) from exc

    def listar_servicios(self, cur: psycopg.Cursor[dict[str, Any]]) -> list[Servicio]:
        cur.execute(
            """
            SELECT servicio_id, nombre, duracion_min, plazo_cancelacion_horas
            FROM agenda.servicio
            ORDER BY servicio_id
            """
        )
        return [
            Servicio(
                servicio_id=str(fila["servicio_id"]),
                nombre=str(fila["nombre"]),
                duracion_min=int(fila["duracion_min"]),
                plazo_cancelacion_horas=int(fila["plazo_cancelacion_horas"]),
            )
            for fila in cur.fetchall()
        ]

    def buscar_servicio_por_id(
        self, cur: psycopg.Cursor[dict[str, Any]], servicio_id: str
    ) -> Servicio | None:
        cur.execute(
            """
            SELECT servicio_id, nombre, duracion_min, plazo_cancelacion_horas
            FROM agenda.servicio
            WHERE lower(btrim(servicio_id)) = lower(btrim(%s))
            """,
            (servicio_id,),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        return Servicio(
            servicio_id=str(fila["servicio_id"]),
            nombre=str(fila["nombre"]),
            duracion_min=int(fila["duracion_min"]),
            plazo_cancelacion_horas=int(fila["plazo_cancelacion_horas"]),
        )

    def buscar_servicio_por_nombre(
        self, cur: psycopg.Cursor[dict[str, Any]], nombre: str
    ) -> Servicio | None:
        cur.execute(
            """
            SELECT servicio_id, nombre, duracion_min, plazo_cancelacion_horas
            FROM agenda.servicio
            WHERE lower(btrim(nombre)) = lower(btrim(%s))
            """,
            (nombre,),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        return Servicio(
            servicio_id=str(fila["servicio_id"]),
            nombre=str(fila["nombre"]),
            duracion_min=int(fila["duracion_min"]),
            plazo_cancelacion_horas=int(fila["plazo_cancelacion_horas"]),
        )

    def listar_horarios(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        servicio_id: str | None = None,
        sucursal_id: int | None = None,
        dia_semana: int | None = None,
    ) -> list[HorarioAtencion]:
        condiciones: list[str] = []
        parametros: list[Any] = []
        if servicio_id is not None:
            condiciones.append("servicio_id = %s")
            parametros.append(servicio_id)
        if sucursal_id is not None:
            condiciones.append("sucursal_id = %s")
            parametros.append(sucursal_id)
        if dia_semana is not None:
            condiciones.append("dia_semana = %s")
            parametros.append(dia_semana)

        where = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
        cur.execute(
            f"""
            SELECT servicio_id, sucursal_id, sucursal_nombre, dia_semana,
                   hora_inicio, hora_fin, calendario_google
            FROM agenda.horario_atencion
            {where}
            ORDER BY servicio_id, sucursal_id, dia_semana, hora_inicio
            """,
            tuple(parametros),
        )
        return [
            HorarioAtencion(
                servicio_id=str(fila["servicio_id"]),
                sucursal_id=int(fila["sucursal_id"]),
                sucursal_nombre=str(fila["sucursal_nombre"]),
                dia_semana=int(fila["dia_semana"]),
                hora_inicio=fila["hora_inicio"],
                hora_fin=fila["hora_fin"],
                calendario_google=str(fila["calendario_google"]),
            )
            for fila in cur.fetchall()
        ]

    def obtener_sucursal(
        self, cur: psycopg.Cursor[dict[str, Any]], sucursal_id: int
    ) -> SucursalInfo | None:
        cur.execute(
            """
            SELECT sucursal_id, sucursal_nombre, calendario_google
            FROM agenda.horario_atencion
            WHERE sucursal_id = %s
            ORDER BY servicio_id, dia_semana, hora_inicio
            LIMIT 1
            """,
            (sucursal_id,),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        return SucursalInfo(
            sucursal_id=int(fila["sucursal_id"]),
            sucursal_nombre=str(fila["sucursal_nombre"]),
            calendario_google=str(fila["calendario_google"]),
        )

    def obtener_calendario_sucursal(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        sucursal_id: int,
        servicio_id: str | None = None,
    ) -> str | None:
        if servicio_id is not None:
            cur.execute(
                """
                SELECT calendario_google
                FROM agenda.horario_atencion
                WHERE sucursal_id = %s AND servicio_id = %s
                LIMIT 1
                """,
                (sucursal_id, servicio_id),
            )
            fila = cur.fetchone()
            if fila is not None:
                return str(fila["calendario_google"])

        cur.execute(
            """
            SELECT calendario_google
            FROM agenda.horario_atencion
            WHERE sucursal_id = %s
            LIMIT 1
            """,
            (sucursal_id,),
        )
        fila = cur.fetchone()
        return str(fila["calendario_google"]) if fila is not None else None

    def obtener_bloques_ocupados(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        sucursal_id: int,
        inicio: datetime,
        fin: datetime,
    ) -> list[IntervaloTiempo]:
        cur.execute(
            """
            SELECT inicio, fin
            FROM agenda.obtener_bloques_ocupados_sucursal(%s, %s, %s)
            """,
            (sucursal_id, inicio, fin),
        )
        return [
            IntervaloTiempo(inicio=fila["inicio"], fin=fila["fin"])
            for fila in cur.fetchall()
        ]

    def bloquear_agenda_dia(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        sucursal_id: int,
        fecha_ordinal: int,
    ) -> None:
        """Serializa reservas simultáneas de la misma sucursal/día evitando deadlocks en GiST."""
        cur.execute(
            "SELECT pg_advisory_xact_lock(%s::int4, %s::int4)",
            (sucursal_id & 0x7FFFFFFF, fecha_ordinal),
        )

    def insertar_cita(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        cliente_id: int,
        sucursal_id: int,
        servicio_id: str,
        servicio_nombre: str,
        inicio: datetime,
        fin: datetime,
        creada_por: str,
    ) -> Cita:
        cur.execute(
            """
            INSERT INTO agenda.cita (
                cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por
            )
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING cita_id, cliente_id, sucursal_id, servicio_id,
                      inicio, fin, estado, asistio, google_event_id,
                      creada_en, creada_por
            """,
            (cliente_id, sucursal_id, servicio_id, inicio, fin, creada_por),
        )
        fila = cur.fetchone()
        assert fila is not None
        return _fila_a_cita(fila, servicio_nombre=servicio_nombre)

    def guardar_evento_google_calendar(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        cita_id: int,
        google_event_id: str,
        servicio_nombre: str | None = None,
    ) -> Cita:
        cur.execute(
            """
            UPDATE agenda.cita
            SET google_event_id = %s
            WHERE cita_id = %s
            RETURNING cita_id, cliente_id, sucursal_id, servicio_id,
                      inicio, fin, estado, asistio, google_event_id,
                      creada_en, creada_por
            """,
            (google_event_id, cita_id),
        )
        fila = cur.fetchone()
        if fila is None:
            raise ErrorBaseDatos("No fue posible asociar el evento de Google Calendar a la cita.")
        return _fila_a_cita(fila, servicio_nombre=servicio_nombre)

    def obtener_cita_para_actualizar(
        self, cur: psycopg.Cursor[dict[str, Any]], cita_id: int
    ) -> tuple[Cita, int] | None:
        cur.execute(
            """
            SELECT c.cita_id, c.cliente_id, c.sucursal_id, c.servicio_id,
                   s.nombre AS servicio_nombre, s.plazo_cancelacion_horas,
                   c.inicio, c.fin, c.estado, c.asistio, c.google_event_id,
                   c.creada_en, c.creada_por
            FROM agenda.cita c
            JOIN agenda.servicio s ON s.servicio_id = c.servicio_id
            WHERE c.cita_id = %s
            FOR UPDATE OF c
            """,
            (cita_id,),
        )
        fila = cur.fetchone()
        if fila is None:
            return None
        return _fila_a_cita(fila), int(fila["plazo_cancelacion_horas"])

    def listar_citas_futuras_cliente(
        self, cur: psycopg.Cursor[dict[str, Any]], desde: datetime
    ) -> list[Cita]:
        cur.execute(
            """
            SELECT c.cita_id, c.cliente_id, c.sucursal_id, c.servicio_id,
                   s.nombre AS servicio_nombre, c.inicio, c.fin, c.estado,
                   c.asistio, c.google_event_id, c.creada_en, c.creada_por
            FROM agenda.cita c
            JOIN agenda.servicio s ON s.servicio_id = c.servicio_id
            WHERE c.inicio >= %s
            ORDER BY c.inicio ASC
            """,
            (desde,),
        )
        return [_fila_a_cita(fila) for fila in cur.fetchall()]

    def listar_agenda_sucursal(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        sucursal_id: int,
        inicio_dia: datetime,
        fin_dia: datetime,
    ) -> list[Cita]:
        cur.execute(
            """
            SELECT c.cita_id, c.cliente_id, c.sucursal_id, c.servicio_id,
                   s.nombre AS servicio_nombre, c.inicio, c.fin, c.estado,
                   c.asistio, c.google_event_id, c.creada_en, c.creada_por
            FROM agenda.cita c
            JOIN agenda.servicio s ON s.servicio_id = c.servicio_id
            WHERE c.sucursal_id = %s
              AND c.inicio >= %s
              AND c.inicio < %s
            ORDER BY c.inicio ASC
            """,
            (sucursal_id, inicio_dia, fin_dia),
        )
        return [_fila_a_cita(fila) for fila in cur.fetchall()]

    def marcar_cita_cancelada(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        cita_id: int,
        servicio_nombre: str | None = None,
    ) -> Cita | None:
        cur.execute(
            """
            UPDATE agenda.cita
            SET estado = 'cancelada'
            WHERE cita_id = %s
            RETURNING cita_id, cliente_id, sucursal_id, servicio_id,
                      inicio, fin, estado, asistio, google_event_id,
                      creada_en, creada_por
            """,
            (cita_id,),
        )
        fila = cur.fetchone()
        return _fila_a_cita(fila, servicio_nombre=servicio_nombre) if fila is not None else None

    def actualizar_asistencia_cita(
        self,
        cur: psycopg.Cursor[dict[str, Any]],
        *,
        cita_id: int,
        asistio: bool,
        servicio_nombre: str | None = None,
    ) -> Cita | None:
        cur.execute(
            """
            UPDATE agenda.cita
            SET asistio = %s
            WHERE cita_id = %s
            RETURNING cita_id, cliente_id, sucursal_id, servicio_id,
                      inicio, fin, estado, asistio, google_event_id,
                      creada_en, creada_por
            """,
            (asistio, cita_id),
        )
        fila = cur.fetchone()
        return _fila_a_cita(fila, servicio_nombre=servicio_nombre) if fila is not None else None
