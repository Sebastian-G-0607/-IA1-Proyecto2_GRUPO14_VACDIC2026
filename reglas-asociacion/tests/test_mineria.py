from __future__ import annotations

import pandas as pd
import pytest

from reglas_asociacion.mineria import minar_reglas


def _catalogo() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "producto_id": [1, 2, 3, 4],
            "nombre": ["A", "B", "C", "D"],
            "presentacion": ["p1", "p2", "p3", "p4"],
        }
    )


def _matriz_patrones() -> pd.DataFrame:
    filas: list[dict[int, bool]] = []
    # A y B fuertemente asociados (lift > 1)
    for _ in range(30):
        filas.append({1: True, 2: True, 3: False, 4: False})
    # C y D mutuamente excluyentes respecto a A/B (generan pares negativos lift < 1)
    for _ in range(35):
        filas.append({1: False, 2: False, 3: True, 4: False})
    for _ in range(35):
        filas.append({1: False, 2: False, 3: False, 4: True})
    # Co-ocurrencia débil A+C (lift < 1)
    for _ in range(5):
        filas.append({1: True, 2: False, 3: True, 4: False})
    return pd.DataFrame(filas, dtype=bool)


def test_paridad_fpgrowth_y_apriori_descarta_lift_menor_igual_1() -> None:
    matriz = _matriz_patrones()
    cat = _catalogo()

    res_fp = minar_reglas(matriz, cat, algoritmo="fpgrowth", min_support=0.04, min_confidence=0.1, min_lift=1.0)
    res_ap = minar_reglas(matriz, cat, algoritmo="apriori", min_support=0.04, min_confidence=0.1, min_lift=1.0)

    assert len(res_fp.reglas) == 2
    assert res_fp.reglas == res_ap.reglas
    assert res_fp.reglas_descartadas_lift_le_1 > 0
    for regla in res_fp.reglas:
        assert regla["lift"] > 1.0
        ant_ids = {x["producto_id"] for x in regla["antecedents"]}
        cons_ids = {x["producto_id"] for x in regla["consequents"]}
        assert ant_ids.isdisjoint(cons_ids)


def test_minar_reglas_valida_parametros_y_matriz_vacia() -> None:
    cat = _catalogo()
    with pytest.raises(ValueError, match="Algoritmo inválido"):
        minar_reglas(pd.DataFrame(), cat, algoritmo="eclat")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="min_support"):
        minar_reglas(pd.DataFrame(), cat, min_support=0.0)
    with pytest.raises(ValueError, match="min_confidence"):
        minar_reglas(pd.DataFrame(), cat, min_confidence=1.5)
    with pytest.raises(ValueError, match="min_lift"):
        minar_reglas(pd.DataFrame(), cat, min_lift=0.0)
    with pytest.raises(ValueError, match="max_len"):
        minar_reglas(pd.DataFrame(), cat, max_len=1)

    vacio = minar_reglas(pd.DataFrame(dtype=bool), cat)
    assert vacio.reglas == []
    assert vacio.itemsets_frecuentes == 0
