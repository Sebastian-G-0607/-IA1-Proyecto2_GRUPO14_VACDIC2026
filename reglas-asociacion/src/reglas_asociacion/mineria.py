"""Minería de reglas de asociación con Apriori o FP-Growth (mlxtend)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd
from mlxtend.frequent_patterns import apriori, association_rules, fpgrowth

AlgoritmoMineria = Literal["fpgrowth", "apriori"]
ALGORITMOS_VALIDOS: tuple[AlgoritmoMineria, ...] = ("fpgrowth", "apriori")


@dataclass(frozen=True, slots=True)
class ResultadoMineria:
    """Reglas finales validadas junto con trazabilidad de descartes."""

    reglas: list[dict[str, Any]]
    algoritmo: AlgoritmoMineria
    min_support: float
    min_confidence: float
    min_lift: float
    itemsets_frecuentes: int
    reglas_candidatas_antes_lift: int
    reglas_descartadas_lift_le_1: int


def _validar_parametros(
    algoritmo: str,
    min_support: float,
    min_confidence: float,
    min_lift: float,
    max_len: int | None,
) -> None:
    if algoritmo not in ALGORITMOS_VALIDOS:
        raise ValueError(f"Algoritmo inválido: {algoritmo!r}. Use uno de {ALGORITMOS_VALIDOS}.")
    if not (0.0 < min_support <= 1.0):
        raise ValueError(f"min_support debe estar en (0, 1]; se recibió {min_support}.")
    if not (0.0 < min_confidence <= 1.0):
        raise ValueError(f"min_confidence debe estar en (0, 1]; se recibió {min_confidence}.")
    if min_lift <= 0.0:
        raise ValueError(f"min_lift debe ser mayor que 0; se recibió {min_lift}.")
    if max_len is not None and max_len < 2:
        raise ValueError(f"max_len debe ser >= 2 o None; se recibió {max_len}.")


def _construir_mapa_productos(producto: pd.DataFrame) -> dict[int, dict[str, Any]]:
    mapa: dict[int, dict[str, Any]] = {}
    for row in producto.itertuples(index=False):
        pid = int(row.producto_id)
        mapa[pid] = {
            "producto_id": pid,
            "nombre": str(row.nombre).strip(),
            "presentacion": str(row.presentacion).strip(),
        }
    return mapa


def minar_reglas(
    matriz_canastas: pd.DataFrame,
    producto: pd.DataFrame,
    *,
    algoritmo: AlgoritmoMineria = "fpgrowth",
    min_support: float = 0.01,
    min_confidence: float = 0.2,
    min_lift: float = 1.0,
    max_len: int | None = 3,
) -> ResultadoMineria:
    """Extrae reglas ordenadas por (lift, confidence, support) descartando lift <= 1."""
    _validar_parametros(algoritmo, min_support, min_confidence, min_lift, max_len)

    if matriz_canastas.empty or matriz_canastas.shape[1] < 2:
        return ResultadoMineria(
            reglas=[],
            algoritmo=algoritmo,
            min_support=min_support,
            min_confidence=min_confidence,
            min_lift=min_lift,
            itemsets_frecuentes=0,
            reglas_candidatas_antes_lift=0,
            reglas_descartadas_lift_le_1=0,
        )

    mapa_productos = _construir_mapa_productos(producto)
    matriz_bool = matriz_canastas.astype(bool)

    if algoritmo == "fpgrowth":
        frecuentes = fpgrowth(
            matriz_bool,
            min_support=min_support,
            use_colnames=True,
            max_len=max_len,
        )
    else:
        frecuentes = apriori(
            matriz_bool,
            min_support=min_support,
            use_colnames=True,
            max_len=max_len,
        )

    if frecuentes.empty:
        return ResultadoMineria(
            reglas=[],
            algoritmo=algoritmo,
            min_support=min_support,
            min_confidence=min_confidence,
            min_lift=min_lift,
            itemsets_frecuentes=0,
            reglas_candidatas_antes_lift=0,
            reglas_descartadas_lift_le_1=0,
        )

    candidatas = association_rules(
        frecuentes,
        metric="confidence",
        min_threshold=min_confidence,
    )
    total_candidatas = int(len(candidatas))

    if candidatas.empty:
        return ResultadoMineria(
            reglas=[],
            algoritmo=algoritmo,
            min_support=min_support,
            min_confidence=min_confidence,
            min_lift=min_lift,
            itemsets_frecuentes=int(len(frecuentes)),
            reglas_candidatas_antes_lift=0,
            reglas_descartadas_lift_le_1=0,
        )

    umbral_lift_efectivo = max(1.0, float(min_lift))
    filtradas = candidatas[candidatas["lift"] > umbral_lift_efectivo].copy()
    descartadas_lift = int((candidatas["lift"] <= 1.0).sum())

    reglas_salida: list[dict[str, Any]] = []
    for row in filtradas.itertuples(index=False):
        ant_ids = sorted(int(x) for x in row.antecedents)
        cons_ids = sorted(int(x) for x in row.consequents)

        if not ant_ids or not cons_ids:
            continue
        if set(ant_ids).intersection(cons_ids):
            continue

        sup = round(float(row.support), 6)
        conf = round(float(row.confidence), 6)
        lift = round(float(row.lift), 6)
        if not (0.0 < sup <= 1.0 and 0.0 < conf <= 1.0 and lift > 1.0):
            continue

        reglas_salida.append(
            {
                "antecedents": [mapa_productos[pid] for pid in ant_ids],
                "consequents": [mapa_productos[pid] for pid in cons_ids],
                "support": sup,
                "confidence": conf,
                "lift": lift,
            }
        )

    reglas_salida.sort(
        key=lambda r: (
            -r["lift"],
            -r["confidence"],
            -r["support"],
            [a["producto_id"] for a in r["antecedents"]],
            [c["producto_id"] for c in r["consequents"]],
        )
    )

    return ResultadoMineria(
        reglas=reglas_salida,
        algoritmo=algoritmo,
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
        itemsets_frecuentes=int(len(frecuentes)),
        reglas_candidatas_antes_lift=total_candidatas,
        reglas_descartadas_lift_le_1=descartadas_lift,
    )
