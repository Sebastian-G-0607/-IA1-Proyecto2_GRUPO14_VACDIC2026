"""Cargadores y exportadores no destructivos para tablas del esquema farmacia."""

from __future__ import annotations

import io
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping, Sequence

import pandas as pd

from limpieza_datos.esquema import DEFINICION_TABLAS, ORDEN_TOPOLOGICO_TABLAS, TABLAS_ANALITICAS

_PATRON_COPY = re.compile(
    r"^COPY\s+(?:(?P<esquema>[a-zA-Z_]\w*)\.)?(?P<tabla>[a-zA-Z_]\w*)\s*"
    r"\((?P<columnas>[^)]+)\)\s+FROM\s+stdin;\s*$",
    re.IGNORECASE,
)


def _primer_valor_env(entorno: Mapping[str, str], claves: Sequence[str], defecto: str = "") -> str:
    for clave in claves:
        valor = entorno.get(clave, "").strip()
        if valor:
            return valor
    return defecto


@dataclass(frozen=True, slots=True)
class ConfiguracionPostgresql:
    """Parametros de conexion solo lectura hacia PostgreSQL configurables por entorno."""

    host: str = "localhost"
    port: int = 5432
    dbname: str = ""
    user: str = ""
    password: str = field(default="", repr=False)
    esquema: str = "farmacia"
    sslmode: str = "prefer"
    connect_timeout: int = 10
    dsn: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-zA-Z_]\w*", self.esquema):
            raise ValueError(f"Nombre de esquema invalido: {self.esquema}")
        if self.port <= 0 or self.port > 65535:
            raise ValueError("El puerto de PostgreSQL debe estar entre 1 y 65535.")
        if self.connect_timeout <= 0:
            raise ValueError("connect_timeout debe ser un entero positivo.")
        if not self.dsn and (not self.dbname or not self.user or not self.password):
            raise ValueError(
                "Debe definir FARMACIA_DB_DSN/DATABASE_URL o bien base de datos, usuario y "
                "contrasena mediante variables de entorno."
            )

    @classmethod
    def desde_entorno(
        cls,
        entorno: Mapping[str, str] | None = None,
    ) -> ConfiguracionPostgresql:
        """Construye la configuracion leyendo variables de entorno sin credenciales fijas."""
        env = os.environ if entorno is None else entorno
        esquema = _primer_valor_env(env, ("FARMACIA_DB_SCHEMA", "DB_SCHEMA"), "farmacia")
        timeout_raw = _primer_valor_env(
            env, ("FARMACIA_DB_CONNECT_TIMEOUT", "DB_CONNECT_TIMEOUT_SECONDS"), "10"
        )
        try:
            connect_timeout = int(timeout_raw)
        except ValueError as exc:
            raise ValueError(f"Tiempo de espera de conexion invalido: {timeout_raw}") from exc

        dsn = _primer_valor_env(env, ("FARMACIA_DB_DSN", "DATABASE_URL", "DB_DSN_GERENTE", "DB_DSN"))
        if dsn:
            return cls(esquema=esquema, connect_timeout=connect_timeout, dsn=dsn)

        host = _primer_valor_env(env, ("FARMACIA_DB_HOST", "DB_HOST", "PGHOST"), "localhost")
        port_raw = _primer_valor_env(
            env, ("FARMACIA_DB_PORT", "DB_PORT", "DB_EXPOSED_PORT", "PGPORT"), "5432"
        )
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise ValueError(f"Puerto de PostgreSQL invalido: {port_raw}") from exc

        dbname = _primer_valor_env(env, ("FARMACIA_DB_NAME", "DB_NAME", "POSTGRES_DB", "PGDATABASE"))
        user = _primer_valor_env(
            env, ("FARMACIA_DB_USER", "DB_USER", "DB_USER_GERENTE", "PGUSER")
        )
        password = _primer_valor_env(
            env, ("FARMACIA_DB_PASSWORD", "DB_PASSWORD", "DB_PASSWORD_GERENTE", "PGPASSWORD")
        )
        sslmode = _primer_valor_env(
            env, ("FARMACIA_DB_SSLMODE", "DB_SSLMODE", "PGSSLMODE"), "prefer"
        )

        return cls(
            host=host,
            port=port,
            dbname=dbname,
            user=user,
            password=password,
            esquema=esquema,
            sslmode=sslmode,
            connect_timeout=connect_timeout,
        )

    def parametros_conexion(self) -> dict[str, Any]:
        """Devuelve argumentos seguros para psycopg.connect forzando sesion de solo lectura."""
        opciones_ro = "-c default_transaction_read_only=on"
        if self.dsn:
            return {
                "conninfo": self.dsn,
                "connect_timeout": self.connect_timeout,
                "options": opciones_ro,
            }
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.dbname,
            "user": self.user,
            "password": self.password,
            "sslmode": self.sslmode,
            "connect_timeout": self.connect_timeout,
            "options": opciones_ro,
        }


def copiar_tablas(tablas: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Devuelve copias independientes de cada DataFrame para evitar mutaciones externas."""
    return {nombre: df.copy(deep=True) for nombre, df in tablas.items()}


def cargar_desde_csv(
    directorio: str | Path,
    tablas: Sequence[str] | None = None,
    encoding: str = "utf-8",
) -> dict[str, pd.DataFrame]:
    """Carga tablas desde archivos CSV (<tabla>.csv) sin alterar los archivos originales."""
    ruta_base = Path(directorio)
    if not ruta_base.is_dir():
        raise FileNotFoundError(f"El directorio de archivos CSV no existe: {ruta_base}")

    nombres = tuple(tablas) if tablas is not None else ORDEN_TOPOLOGICO_TABLAS
    resultado: dict[str, pd.DataFrame] = {}

    for nombre in nombres:
        archivo = ruta_base / f"{nombre}.csv"
        if archivo.is_file():
            resultado[nombre] = pd.read_csv(
                archivo,
                encoding=encoding,
                keep_default_na=True,
                dtype=object,
            )

    return resultado


def cargar_desde_sql_copy(
    ruta_sql: str | Path,
    tablas: Sequence[str] | None = None,
    esquema: str = "farmacia",
    encoding: str = "utf-8",
) -> dict[str, pd.DataFrame]:
    """Lee bloques COPY ... FROM stdin de un volcado SQL de PostgreSQL en modo solo lectura."""
    archivo = Path(ruta_sql)
    if not archivo.is_file():
        raise FileNotFoundError(f"El archivo SQL no existe: {archivo}")

    permitidas = set(tablas) if tablas is not None else set(DEFINICION_TABLAS.keys())
    resultado: dict[str, pd.DataFrame] = {}

    tabla_actual: str | None = None
    columnas_actuales: list[str] = []
    lineas_buffer: list[str] = []

    with archivo.open("r", encoding=encoding) as manejador:
        for linea in manejador:
            if tabla_actual is None:
                coincidencia = _PATRON_COPY.match(linea)
                if not coincidencia:
                    continue
                esquema_linea = coincidencia.group("esquema")
                nombre_tabla = coincidencia.group("tabla")
                if esquema_linea and esquema_linea != esquema:
                    continue
                if nombre_tabla not in permitidas:
                    continue
                tabla_actual = nombre_tabla
                columnas_actuales = [
                    col.strip().strip('"')
                    for col in coincidencia.group("columnas").split(",")
                ]
                lineas_buffer = []
            elif linea.rstrip("\r\n") == r"\.":
                contenido = "".join(lineas_buffer)
                if contenido:
                    df = pd.read_csv(
                        io.StringIO(contenido),
                        sep="\t",
                        names=columnas_actuales,
                        na_values=[r"\N"],
                        keep_default_na=False,
                        dtype=object,
                    )
                else:
                    df = pd.DataFrame(columns=columnas_actuales)
                resultado[tabla_actual] = df
                tabla_actual = None
                columnas_actuales = []
                lineas_buffer = []
            else:
                lineas_buffer.append(linea)

    return resultado


@contextmanager
def abrir_conexion_postgresql_solo_lectura(
    configuracion: ConfiguracionPostgresql | None = None,
) -> Iterator[Any]:
    """Abre una conexion psycopg estrictamente de solo lectura y la cierra al finalizar."""
    try:
        import psycopg
    except ImportError as exc:
        raise RuntimeError(
            "Para conectarse a PostgreSQL instale la dependencia opcional 'postgres' (psycopg)."
        ) from exc

    cfg = configuracion or ConfiguracionPostgresql.desde_entorno()
    conexion = psycopg.connect(**cfg.parametros_conexion())
    try:
        yield conexion
    finally:
        conexion.close()


def _tiene_permiso_lectura(cursor: Any, esquema: str, tabla: str) -> bool:
    cursor.execute(
        "SELECT to_regclass(%s) IS NOT NULL AND has_table_privilege(current_user, %s, 'SELECT')",
        (f'"{esquema}"."{tabla}"', f'"{esquema}"."{tabla}"'),
    )
    fila = cursor.fetchone()
    return bool(fila and fila[0])


def cargar_desde_postgresql(
    conexion: Any,
    tablas: Sequence[str] | None = None,
    esquema: str = "farmacia",
    omitir_sin_permiso: bool = False,
) -> dict[str, pd.DataFrame]:
    """Extrae tablas desde una conexion DB-API (como psycopg) usando solo consultas SELECT."""
    if not re.fullmatch(r"[a-zA-Z_]\w*", esquema):
        raise ValueError(f"Nombre de esquema invalido: {esquema}")

    nombres = tuple(tablas) if tablas is not None else ORDEN_TOPOLOGICO_TABLAS
    resultado: dict[str, pd.DataFrame] = {}

    with conexion.cursor() as cursor:
        for nombre in nombres:
            if nombre not in DEFINICION_TABLAS:
                raise ValueError(f"Tabla no reconocida en el esquema farmacia: {nombre}")
            if omitir_sin_permiso and not _tiene_permiso_lectura(cursor, esquema, nombre):
                continue
            cursor.execute(f'SELECT * FROM "{esquema}"."{nombre}"')
            filas = cursor.fetchall()
            columnas = [desc[0] for desc in cursor.description]
            resultado[nombre] = pd.DataFrame(filas, columns=columnas)

    return resultado


def cargar_desde_postgresql_env(
    configuracion: ConfiguracionPostgresql | None = None,
    tablas: Sequence[str] | None = None,
    omitir_sin_permiso: bool = True,
) -> dict[str, pd.DataFrame]:
    """Carga tablas de PostgreSQL en modo solo lectura usando variables de entorno."""
    cfg = configuracion or ConfiguracionPostgresql.desde_entorno()
    seleccion = tuple(tablas) if tablas is not None else TABLAS_ANALITICAS
    with abrir_conexion_postgresql_solo_lectura(cfg) as conexion:
        return cargar_desde_postgresql(
            conexion,
            tablas=seleccion,
            esquema=cfg.esquema,
            omitir_sin_permiso=omitir_sin_permiso,
        )


def exportar_a_csv(
    tablas: Mapping[str, pd.DataFrame],
    directorio_destino: str | Path,
    encoding: str = "utf-8",
) -> dict[str, Path]:
    """Exporta tablas limpias a un directorio destino independiente sin tocar las fuentes."""
    destino = Path(directorio_destino)
    destino.mkdir(parents=True, exist_ok=True)
    rutas: dict[str, Path] = {}

    for nombre, df in tablas.items():
        ruta_archivo = destino / f"{nombre}.csv"
        df.to_csv(ruta_archivo, index=False, encoding=encoding)
        rutas[nombre] = ruta_archivo

    return rutas
