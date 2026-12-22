"""Cargadores y exportadores no destructivos para tablas del esquema farmacia."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Any, Mapping, Sequence

import pandas as pd

from limpieza_datos.esquema import DEFINICION_TABLAS, ORDEN_TOPOLOGICO_TABLAS

_PATRON_COPY = re.compile(
    r"^COPY\s+(?:(?P<esquema>[a-zA-Z_]\w*)\.)?(?P<tabla>[a-zA-Z_]\w*)\s*"
    r"\((?P<columnas>[^)]+)\)\s+FROM\s+stdin;\s*$",
    re.IGNORECASE,
)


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


def cargar_desde_postgresql(
    conexion: Any,
    tablas: Sequence[str] | None = None,
    esquema: str = "farmacia",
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
            cursor.execute(f'SELECT * FROM "{esquema}"."{nombre}"')
            filas = cursor.fetchall()
            columnas = [desc[0] for desc in cursor.description]
            resultado[nombre] = pd.DataFrame(filas, columns=columnas)

    return resultado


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
