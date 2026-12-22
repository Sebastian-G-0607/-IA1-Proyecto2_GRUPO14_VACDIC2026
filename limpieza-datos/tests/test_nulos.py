"""Pruebas unitarias para deteccion y tratamiento de valores nulos."""

from __future__ import annotations

import pandas as pd

from limpieza_datos.nulos import tratar_nulos_tablas


def test_imputa_valores_recuperables_y_conserva_nulos_permitidos(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    # Inyectar nulos imputables y sentinelas textuales
    tablas["laboratorio"].loc[0, "tipo"] = "N/A"
    tablas["producto"].loc[0, "precio_venta"] = None
    tablas["producto"].loc[0, "costo"] = None
    tablas["producto"]["requiere_receta"] = tablas["producto"]["requiere_receta"].astype(object)
    tablas["producto"].loc[0, "requiere_receta"] = ""
    tablas["detalle_venta"].loc[0, "descuento"] = None
    tablas["detalle_venta"].loc[1, "precio_unitario"] = None
    tablas["venta"].loc[0, "total"] = None
    tablas["abastecimiento"].loc[0, "laboratorio_id"] = None
    tablas["abastecimiento"].loc[0, "estado"] = None

    # Inventario con valor intermedio nulo: imputacion causal debe usar solo el pasado (40, no 60)
    tablas["inventario"] = pd.DataFrame(
        [
            {"inventario_id": 1, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-06", "existencias": 40},
            {"inventario_id": 2, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-13", "existencias": None},
            {"inventario_id": 3, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-20", "existencias": 60},
        ]
    )

    limpias, resumenes, _ = tratar_nulos_tablas(tablas)

    assert limpias["laboratorio"].loc[0, "tipo"] in ("marca", "generico")
    assert limpias["producto"].loc[0, "precio_venta"] == 25.00
    assert limpias["producto"].loc[0, "costo"] > 0
    assert bool(limpias["producto"].loc[0, "requiere_receta"]) is False
    assert limpias["producto"]["requiere_receta"].dtype == bool
    assert limpias["detalle_venta"].loc[0, "descuento"] == 0.0
    assert limpias["detalle_venta"].loc[1, "precio_unitario"] == 18.0
    assert limpias["venta"].loc[0, "total"] == 50.0
    assert int(limpias["abastecimiento"].loc[0, "laboratorio_id"]) == 1
    assert limpias["abastecimiento"].loc[0, "estado"] == "entregado"
    assert int(limpias["inventario"].loc[1, "existencias"]) == 40

    # Nulos legitimamente permitidos deben conservarse sin descartarse
    assert pd.isna(limpias["venta"].loc[1, "cliente_id"])
    assert pd.isna(limpias["cliente"].loc[1, "correo"])
    assert pd.isna(limpias["abastecimiento"].loc[1, "fecha_entrega"])
    assert resumenes["producto"].nulos_imputados_total >= 3


def test_descarta_nulos_en_llaves_o_columnas_criticas(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["venta"] = pd.concat(
        [
            tablas["venta"],
            pd.DataFrame(
                [{"venta_id": 999, "fecha": None, "sucursal_id": 1, "cliente_id": 1, "total": 20.0}]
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
                        "detalle_id": 9999,
                        "venta_id": 101,
                        "producto_id": 1,
                        "cantidad": None,
                        "precio_unitario": 25.0,
                        "descuento": 0.0,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["promocion"] = pd.concat(
        [
            tablas["promocion"],
            pd.DataFrame(
                [
                    {
                        "promocion_id": 99,
                        "nombre": "Promo sin alcance",
                        "producto_id": None,
                        "categoria": None,
                        "sucursal_id": None,
                        "fecha_inicio": "2025-01-01",
                        "fecha_fin": "2025-01-10",
                        "descuento_pct": 15.0,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )

    limpias, resumenes, descartados = tratar_nulos_tablas(tablas)

    assert 999 not in set(limpias["venta"]["venta_id"])
    assert 9999 not in set(limpias["detalle_venta"]["detalle_id"])
    assert 99 not in set(limpias["promocion"]["promocion_id"])
    assert resumenes["venta"].filas_descartadas == 1
    assert resumenes["detalle_venta"].filas_descartadas == 1
    assert resumenes["promocion"].filas_descartadas == 1
    assert "venta" in descartados and "promocion" in descartados


def test_preserva_valor_valido_no_aplica_en_principio_activo(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["producto"].loc[0, "principio_activo"] = "no aplica"

    limpias, resumenes, _ = tratar_nulos_tablas(tablas)

    assert limpias["producto"].loc[0, "principio_activo"] == "no aplica"
    assert resumenes["producto"].nulos_detectados_total == 0


def test_imputa_fecha_registro_desde_venta_con_formato_no_iso(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["cliente"].loc[0, "fecha_registro"] = None
    tablas["venta"].loc[0, "fecha"] = "15/06/2025 09:30:00"

    limpias, resumenes, _ = tratar_nulos_tablas(tablas)

    assert limpias["cliente"].loc[0, "fecha_registro"] == "2025-06-15"
    assert resumenes["cliente"].nulos_imputados_por_columna["fecha_registro"] == 1


def test_imputacion_temporal_no_introduce_fuga_de_informacion_futura(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    # Nulo inicial sin historia previa debe descartarse (nunca backfill desde el futuro)
    # y nulo intermedio debe tomar el valor previo (120), nunca interpolar con el futuro (900)
    tablas["inventario"] = pd.DataFrame(
        [
            {"inventario_id": 1, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-06", "existencias": None},
            {"inventario_id": 2, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-13", "existencias": 120},
            {"inventario_id": 3, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-20", "existencias": None},
            {"inventario_id": 4, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-27", "existencias": 900},
        ]
    )
    tablas["reporte_epidemiologico"] = pd.DataFrame(
        [
            {"reporte_id": 1, "region": "Central", "semana_inicio": "2025-01-06", "casos_ira": None},
            {"reporte_id": 2, "region": "Central", "semana_inicio": "2025-01-13", "casos_ira": 200},
            {"reporte_id": 3, "region": "Central", "semana_inicio": "2025-01-20", "casos_ira": None},
            {"reporte_id": 4, "region": "Central", "semana_inicio": "2025-01-27", "casos_ira": 1000},
        ]
    )
    # Cliente sin ventas y con fecha_registro nula no debe heredar mediana futura de otros clientes
    tablas["cliente"] = pd.concat(
        [
            tablas["cliente"],
            pd.DataFrame(
                [
                    {
                        "cliente_id": 88,
                        "nombre": "Cliente Sin Historial",
                        "genero": "F",
                        "fecha_nacimiento": None,
                        "correo": None,
                        "municipio": None,
                        "afiliado_lealtad": False,
                        "fecha_registro": None,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )

    limpias, _, _ = tratar_nulos_tablas(tablas)

    assert list(limpias["inventario"]["inventario_id"]) == [2, 3, 4]
    assert list(limpias["inventario"]["existencias"]) == [120, 120, 900]
    assert list(limpias["reporte_epidemiologico"]["reporte_id"]) == [2, 3, 4]
    assert list(limpias["reporte_epidemiologico"]["casos_ira"]) == [200, 200, 1000]
    assert 88 not in set(limpias["cliente"]["cliente_id"])
