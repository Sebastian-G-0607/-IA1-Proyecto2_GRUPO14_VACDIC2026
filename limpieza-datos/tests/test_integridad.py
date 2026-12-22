"""Pruebas unitarias para integridad referencial y reconciliacion entre tablas."""

from __future__ import annotations

import pandas as pd

from limpieza_datos.integridad import (
    aplicar_integridad_referencial,
    verificar_integridad_referencial,
)


def test_elimina_huerfanos_nulifica_fk_opcional_y_recalcula_totales(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    # Venta con cliente_id inexistente (FK nullable -> debe nulificarse, conservando la venta)
    tablas["venta"].loc[0, "cliente_id"] = 999
    # Venta con total desincronizado respecto a detalle_venta (esperado 50.0)
    tablas["venta"].loc[0, "total"] = 999.99
    # Venta con sucursal_id inexistente (FK obligatoria -> debe eliminarse en cascada con su detalle)
    tablas["venta"] = pd.concat(
        [
            tablas["venta"],
            pd.DataFrame(
                [
                    {
                        "venta_id": 777,
                        "fecha": "2025-01-12 10:00:00",
                        "sucursal_id": 888,
                        "cliente_id": 1,
                        "total": 25.0,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["detalle_venta"] = pd.concat(
        [
            tablas["detalle_venta"],
            pd.DataFrame(
                [
                    {
                        "detalle_id": 7771,
                        "venta_id": 777,
                        "producto_id": 1,
                        "cantidad": 1,
                        "precio_unitario": 25.0,
                        "descuento": 0.0,
                    },
                    {
                        "detalle_id": 7772,
                        "venta_id": 101,
                        "producto_id": 9999,
                        "cantidad": 1,
                        "precio_unitario": 10.0,
                        "descuento": 0.0,
                    },
                ]
            ),
        ],
        ignore_index=True,
    )

    assert len(verificar_integridad_referencial(tablas)) >= 3

    limpias, resumenes, _ = aplicar_integridad_referencial(tablas)

    assert verificar_integridad_referencial(limpias) == []
    assert 777 not in set(limpias["venta"]["venta_id"])
    assert 7771 not in set(limpias["detalle_venta"]["detalle_id"])
    assert 7772 not in set(limpias["detalle_venta"]["detalle_id"])
    assert pd.isna(limpias["venta"].loc[limpias["venta"]["venta_id"] == 101, "cliente_id"].iloc[0])
    assert limpias["venta"].loc[limpias["venta"]["venta_id"] == 101, "total"].iloc[0] == 50.0
    assert resumenes["venta"].fk_nulificadas == 1
    assert resumenes["venta"].huerfanos_eliminados == 1
    assert resumenes["venta"].totales_recalculados == 1
    assert resumenes["detalle_venta"].huerfanos_eliminados == 2


def test_consolida_colision_inventario_tras_remapeo_de_productos(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["inventario"] = pd.DataFrame(
        [
            {"inventario_id": 1, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-06", "existencias": 30},
            {"inventario_id": 2, "producto_id": 99, "sucursal_id": 1, "fecha": "2025-01-06", "existencias": 20},
        ]
    )

    limpias, resumenes, _ = aplicar_integridad_referencial(
        tablas, mapeos_ids={"producto": {99: 1}}
    )

    assert len(limpias["inventario"]) == 1
    assert int(limpias["inventario"].loc[0, "existencias"]) == 50
    assert resumenes["inventario"].duplicados_post_remapeo_eliminados == 1
    assert verificar_integridad_referencial(limpias) == []
