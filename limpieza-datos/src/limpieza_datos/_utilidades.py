"""Utilidades internas compartidas entre las etapas de limpieza."""

from __future__ import annotations

import unicodedata
from typing import Any, Mapping

import numpy as np
import pandas as pd

from limpieza_datos.esquema import DEFINICION_TABLAS


def quitar_acentos(texto: str) -> str:
    """Elimina marcas diacriticas preservando los caracteres base."""
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )


def es_nulo_escalar(valor: Any) -> bool:
    """Evalua de forma segura si un valor escalar representa un nulo."""
    if valor is None or valor is pd.NA:
        return True
    if isinstance(valor, (float, np.floating)) and np.isnan(valor):
        return True
    if isinstance(valor, pd.Timestamp) and pd.isna(valor):
        return True
    try:
        resultado = pd.isna(valor)
        if isinstance(resultado, (bool, np.bool_)):
            return bool(resultado)
    except (TypeError, ValueError):
        return False
    return False


def convertir_enteros_nullable(df: pd.DataFrame, nombre_tabla: str) -> pd.DataFrame:
    """Convierte columnas enteras declaradas en el esquema al tipo entero nullable Int64."""
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None or df.empty:
        return df
    salida = df.copy()
    for col in definicion.columnas_enteras:
        if col not in salida.columns:
            continue
        numerica = pd.to_numeric(salida[col], errors="coerce")
        if (numerica.isna() | (np.floor(numerica) == numerica)).all():
            salida[col] = numerica.astype("Int64")
    return salida


def remapar_llaves_foraneas(
    tablas: dict[str, pd.DataFrame],
    mapeos_ids: Mapping[str, Mapping[int, int]],
) -> None:
    """Actualiza llaves foraneas en tablas hijas cuando entidades padre fueron consolidadas."""
    if not mapeos_ids:
        return
    for nombre_tabla, df in tablas.items():
        definicion = DEFINICION_TABLAS.get(nombre_tabla)
        if definicion is None or df.empty:
            continue
        modificada = False
        for fk in definicion.llaves_foraneas:
            mapa = mapeos_ids.get(fk.tabla_padre)
            if not mapa or fk.columna not in df.columns:
                continue
            df[fk.columna] = df[fk.columna].map(
                lambda v, m=mapa: m.get(int(v), v) if not es_nulo_escalar(v) else v
            )
            modificada = True
        if modificada:
            tablas[nombre_tabla] = convertir_enteros_nullable(df, nombre_tabla)


def descartar_filas(
    df: pd.DataFrame,
    mascara: pd.Series,
    motivo: str,
    descartados: list[pd.DataFrame],
) -> tuple[pd.DataFrame, int]:
    """Separa y registra filas descartadas junto con su motivo."""
    if not mascara.any():
        return df, 0
    eliminadas = df.loc[mascara].copy()
    eliminadas["_motivo_descarte"] = motivo
    descartados.append(eliminadas)
    return df.loc[~mascara].copy(), int(mascara.sum())
