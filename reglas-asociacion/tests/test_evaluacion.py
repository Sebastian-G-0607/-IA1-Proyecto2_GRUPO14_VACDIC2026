from __future__ import annotations

from datetime import timedelta

import pandas as pd

from reglas_asociacion.datos import construir_catalogo_vivo
from reglas_asociacion.evaluacion import evaluar_temporal


def _dataset_temporal_con_rx() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list[dict]]:
    # 12 productos: 1-6 populares de ruido, 7-12 forman pares fuertes no obvios (baja frecuencia individual)
    # para que el recomendador supere claramente al baseline de más vendidos en Hit@5.
    productos = pd.DataFrame(
        {
            "producto_id": list(range(1, 13)),
            "nombre": [f"Prod {i}" for i in range(1, 13)],
            "presentacion": ["caja"] * 12,
            "categoria": ["cat"] * 12,
            "principio_activo": [f"pa_{i}" for i in range(1, 13)],
            "precio_venta": [25.0] * 12,
            "costo": [10.0] * 12,
            "requiere_receta": [i == 10 for i in range(1, 13)],
        }
    )
    sucursal = pd.DataFrame({"sucursal_id": [1], "estado": ["abierta"]})
    inventario = pd.DataFrame(
        {
            "producto_id": list(range(1, 13)),
            "sucursal_id": [1] * 12,
            "fecha": pd.to_datetime(["2026-10-01"] * 12),
            "existencias": [0 if i == 12 else 50 for i in range(1, 13)],
        }
    )

    ventas_rows = []
    det_rows = []
    vid = 1

    # 20 semanas de entrenamiento + 4 semanas de prueba
    for semana in range(24):
        fecha = pd.Timestamp("2026-05-01") + timedelta(days=semana * 7)
        # 12 ventas individuales de cada uno de los productos populares 1..5
        for pid in (1, 2, 3, 4, 5):
            for _ in range(12):
                ventas_rows.append({"venta_id": vid, "fecha": fecha})
                det_rows.append({"venta_id": vid, "producto_id": pid, "cantidad": 1})
                vid += 1
        # 2 ventas conjuntas de populares (1, 2) para que el baseline sea > 0
        for _ in range(2):
            ventas_rows.append({"venta_id": vid, "fecha": fecha})
            det_rows.append({"venta_id": vid, "producto_id": 1, "cantidad": 1})
            det_rows.append({"venta_id": vid, "producto_id": 2, "cantidad": 1})
            vid += 1
        # Pares específicos de cola larga: (7,8), (9,10 rx), (11,12 agotado)
        for a, b in ((7, 8), (9, 10), (11, 12)):
            for _ in range(4):
                ventas_rows.append({"venta_id": vid, "fecha": fecha})
                det_rows.append({"venta_id": vid, "producto_id": a, "cantidad": 1})
                det_rows.append({"venta_id": vid, "producto_id": b, "cantidad": 1})
                vid += 1

    venta = pd.DataFrame(ventas_rows)
    detalle = pd.DataFrame(det_rows)
    catalogo = construir_catalogo_vivo(
        {"producto": productos, "sucursal": sucursal, "inventario": inventario}
    )
    return venta, detalle, productos, catalogo


def test_evaluacion_temporal_supera_baseline_y_bloquea_rx_y_agotados() -> None:
    venta, detalle, producto, catalogo = _dataset_temporal_con_rx()
    res = evaluar_temporal(
        venta,
        detalle,
        producto,
        catalogo,
        algoritmo="fpgrowth",
        min_support=0.01,
        min_confidence=0.2,
        min_lift=1.0,
        semanas_test=4,
        k=5,
    )
    assert res["evaluado"] is True
    assert res["fecha_corte_train"] < res["fecha_inicio_test"]
    assert res["comparacion_hibrido_vs_baseline"]["supera_linea_base"] is True
    assert res["comparacion_hibrido_vs_baseline"]["mejora_hit_rate_at_5_pct"] >= 20.0
    assert res["validacion_seguridad_cliente"]["productos_receta_recomendados"] == 0
    assert res["validacion_seguridad_cliente"]["productos_sin_stock_recomendados"] == 0
    assert res["validacion_seguridad_cliente"]["cumple_cero_inseguros"] is True


def test_evaluacion_temporal_sin_particion_valida() -> None:
    venta = pd.DataFrame({"venta_id": [1], "fecha": pd.to_datetime(["2026-10-01"])})
    detalle = pd.DataFrame({"venta_id": [1], "producto_id": [1], "cantidad": [1]})
    producto = pd.DataFrame({"producto_id": [1], "nombre": ["A"], "presentacion": ["x"]})
    res = evaluar_temporal(venta, detalle, producto, [], semanas_test=8, k=5)
    assert res["evaluado"] is False
