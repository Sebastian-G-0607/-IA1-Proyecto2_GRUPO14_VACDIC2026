"""Pruebas unitarias para deteccion y gestion de valores atipicos."""

from __future__ import annotations

import pandas as pd

from limpieza_datos.atipicos import detectar_y_tratar_atipicos
from limpieza_datos.configuracion import ConfiguracionLimpieza


def test_reglas_de_negocio_para_atipicos_en_ventas_e_inventario(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["detalle_venta"] = pd.concat(
        [
            tablas["detalle_venta"],
            pd.DataFrame(
                [
                    # Cantidad negativa: debe descartarse
                    {
                        "detalle_id": 2001,
                        "venta_id": 101,
                        "producto_id": 1,
                        "cantidad": -3,
                        "precio_unitario": 25.0,
                        "descuento": 0.0,
                    },
                    # Precio con error de punto decimal (100x catalogo) y descuento > 100
                    {
                        "detalle_id": 2002,
                        "venta_id": 102,
                        "producto_id": 2,
                        "cantidad": 2,
                        "precio_unitario": 1800.0,
                        "descuento": 150.0,
                    },
                    # Cantidad extrema mayor al limite de negocio
                    {
                        "detalle_id": 2003,
                        "venta_id": 103,
                        "producto_id": 3,
                        "cantidad": 500,
                        "precio_unitario": 40.0,
                        "descuento": -10.0,
                    },
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["inventario"].loc[0, "existencias"] = -15
    tablas["promocion"].loc[0, "descuento_pct"] = 120.0

    limpias, resumenes, _ = detectar_y_tratar_atipicos(tablas)

    det = limpias["detalle_venta"]
    assert 2001 not in set(det["detalle_id"])
    assert det.loc[det["detalle_id"] == 2002, "precio_unitario"].iloc[0] == 18.0
    assert det.loc[det["detalle_id"] == 2002, "descuento"].iloc[0] == 0.0
    assert det.loc[det["detalle_id"] == 2003, "cantidad"].iloc[0] <= 100
    assert det.loc[det["detalle_id"] == 2003, "descuento"].iloc[0] == 0.0
    assert int(limpias["inventario"].loc[0, "existencias"]) == 0
    assert len(limpias["promocion"]) == 0
    assert resumenes["detalle_venta"].atipicos_gestionados_total >= 4


def test_deteccion_estadistica_serie_constante_y_picos_extremos(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    # Serie casi constante en abastecimiento con un error extremo de 90000
    filas_abast = [
        {
            "abastecimiento_id": i,
            "laboratorio_id": 1,
            "producto_id": 1,
            "sucursal_id": 1,
            "fecha_pedido": f"2025-01-{(i % 28) + 1:02d}",
            "fecha_entrega": f"2025-02-{(i % 28) + 1:02d}",
            "cantidad_pedida": 80,
            "cantidad_entregada": 80,
            "estado": "entregado",
        }
        for i in range(1, 16)
    ]
    filas_abast.append(
        {
            "abastecimiento_id": 16,
            "laboratorio_id": 1,
            "producto_id": 1,
            "sucursal_id": 1,
            "fecha_pedido": "2025-01-16",
            "fecha_entrega": "2025-02-16",
            "cantidad_pedida": 90000,
            "cantidad_entregada": 90000,
            "estado": "entregado",
        }
    )
    tablas["abastecimiento"] = pd.DataFrame(filas_abast)

    # Serie epidemiologica con variacion natural y un pico corrupto extremo
    filas_epi = [
        {
            "reporte_id": i,
            "region": "Central",
            "semana_inicio": f"2025-01-{(i % 28) + 1:02d}",
            "casos_ira": 200 + (i * 15),
        }
        for i in range(1, 15)
    ]
    filas_epi.append(
        {
            "reporte_id": 15,
            "region": "Central",
            "semana_inicio": "2025-05-01",
            "casos_ira": 500000,
        }
    )
    tablas["reporte_epidemiologico"] = pd.DataFrame(filas_epi)

    limpias_acote, res_acote, _ = detectar_y_tratar_atipicos(
        tablas, ConfiguracionLimpieza(estrategia_atipicos="acotar")
    )
    assert limpias_acote["abastecimiento"]["cantidad_pedida"].max() < 90000
    assert limpias_acote["reporte_epidemiologico"]["casos_ira"].max() < 500000
    assert res_acote["abastecimiento"].atipicos_acotados_o_corregidos >= 1
    assert res_acote["reporte_epidemiologico"].atipicos_acotados_o_corregidos == 1

    limpias_elim, res_elim, _ = detectar_y_tratar_atipicos(
        tablas, ConfiguracionLimpieza(estrategia_atipicos="eliminar")
    )
    assert len(limpias_elim["abastecimiento"]) == 15
    assert len(limpias_elim["reporte_epidemiologico"]) == 14
    assert res_elim["reporte_epidemiologico"].filas_eliminadas == 1


def test_preserva_compras_legitimas_de_mayor_volumen_y_picos_validos(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    # 15 ventas normales de 1..2 unidades y una compra legitima de 15 unidades
    filas_det = [
        {
            "detalle_id": i,
            "venta_id": 101,
            "producto_id": 1,
            "cantidad": 1 + (i % 2),
            "precio_unitario": 25.0,
            "descuento": 0.0,
        }
        for i in range(1, 16)
    ]
    filas_det.append(
        {
            "detalle_id": 16,
            "venta_id": 101,
            "producto_id": 1,
            "cantidad": 15,
            "precio_unitario": 25.0,
            "descuento": 0.0,
        }
    )
    tablas["detalle_venta"] = pd.DataFrame(filas_det)

    limpias, resumenes, _ = detectar_y_tratar_atipicos(tablas)

    assert int(limpias["detalle_venta"].loc[limpias["detalle_venta"]["detalle_id"] == 16, "cantidad"].iloc[0]) == 15
    assert resumenes["detalle_venta"].atipicos_gestionados_total == 0


def test_acote_entero_con_limite_fraccionario_es_estrictamente_idempotente(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    # Serie con limite estadistico fraccionario (p. ej. Q3 + 3*IQR con decimales >= 0.5)
    valores = [10, 12, 15, 18, 22, 25, 30, 35, 42, 48, 55, 62, 70, 85, 50000]
    tablas["inventario"] = pd.DataFrame(
        [
            {
                "inventario_id": i + 1,
                "producto_id": 1,
                "sucursal_id": 1,
                "fecha": f"2025-01-{(i % 28) + 1:02d}",
                "existencias": val,
            }
            for i, val in enumerate(valores)
        ]
    )

    primera, res1, _ = detectar_y_tratar_atipicos(tablas)
    assert res1["inventario"].atipicos_acotados_o_corregidos == 1

    segunda, res2, _ = detectar_y_tratar_atipicos(primera)
    assert res2["inventario"].atipicos_detectados_total == 0
    assert res2["inventario"].atipicos_gestionados_total == 0
    assert list(primera["inventario"]["existencias"]) == list(segunda["inventario"]["existencias"])
