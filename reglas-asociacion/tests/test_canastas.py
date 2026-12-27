from __future__ import annotations

import pandas as pd
import pytest

from reglas_asociacion.canastas import construir_canastas, resumir_comparacion_niveles


def _datos_base() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    venta = pd.DataFrame(
        {
            "venta_id": [1, 2, 3],
            "fecha": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]),
        }
    )
    detalle = pd.DataFrame(
        {
            "venta_id": [1, 1, 1, 2, 2, 3],
            "producto_id": [1, 1, 2, 2, 3, 4],
            "cantidad": [1, 2, 1, 1, 1, 1],
        }
    )
    producto = pd.DataFrame(
        {
            "producto_id": [1, 2, 3, 4],
            "nombre": ["Vitamina C", "Pañuelos", "Bloqueador", "Vibranium-C"],
            "presentacion": ["x10", "x100", "120ml", "x10"],
            "categoria": ["vitaminas", "cuidado personal", "cuidado personal", "vitaminas"],
            "principio_activo": ["ácido ascórbico", "no aplica", "no aplica", "ácido ascórbico + vibranio"],
            "precio_venta": [38.0, 14.0, 120.0, 45.0],
            "costo": [17.0, 6.0, 60.0, 20.0],
            "requiere_receta": [False, False, False, False],
        }
    )
    return venta, detalle, producto


def test_construir_canastas_deduplica_por_venta() -> None:
    venta, detalle, producto = _datos_base()
    res = construir_canastas(venta, detalle, producto, nivel="producto")
    assert res.total_transacciones == 3
    assert res.transacciones_multilinea == 2
    assert res.items_unicos == 4
    assert res.distribucion_tamanos == {1: 1, 2: 2}
    assert bool(res.matriz.loc[1, 1]) is True
    assert bool(res.matriz.loc[1, 2]) is True
    assert bool(res.matriz.loc[1, 3]) is False


def test_comparacion_niveles_alerta_no_aplica() -> None:
    venta, detalle, producto = _datos_base()
    comp = resumir_comparacion_niveles(venta, detalle, producto)
    assert set(comp.keys()) == {"producto", "principio_activo", "categoria"}
    assert "no aplica" in comp["principio_activo"]["alerta_agrupacion"]
    assert "SKU" in comp["producto"]["justificacion_elegida"]


def test_construir_canastas_nivel_invalido_y_vacio() -> None:
    venta, detalle, producto = _datos_base()
    with pytest.raises(ValueError, match="Nivel de agrupación inválido"):
        construir_canastas(venta, detalle, producto, nivel="marca")  # type: ignore[arg-type]

    vacio = construir_canastas(venta.iloc[0:0], detalle.iloc[0:0], producto)
    assert vacio.total_transacciones == 0
    assert vacio.matriz.empty
