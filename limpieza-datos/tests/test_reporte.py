"""Pruebas unitarias para generacion y exportacion del reporte comparativo de calidad."""

from __future__ import annotations

import json

import pandas as pd

from limpieza_datos import limpiar_datos


def test_reporte_comparativo_incluye_todas_las_metricas_y_exportaciones(
    tablas_limpias_base, tmp_path
):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    # Inyectar un caso de cada tipo de problema para verificar el reporte
    tablas["laboratorio"] = pd.concat(
        [
            tablas["laboratorio"],
            pd.DataFrame([{"laboratorio_id": 10, "nombre": "BIOSALUD S.A.", "tipo": None}]),
        ],
        ignore_index=True,
    )
    tablas["sucursal"].loc[0, "fecha_apertura"] = "15/01/2018"
    tablas["venta"] = pd.concat(
        [
            tablas["venta"],
            tablas["venta"].iloc[[0]],  # duplicado exacto
            pd.DataFrame(
                [
                    {
                        "venta_id": 800,
                        "fecha": "2025-02-30 09:00:00",  # fecha imposible
                        "sucursal_id": 1,
                        "cliente_id": 1,
                        "total": 25.0,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["inventario"].loc[0, "existencias"] = -5

    resultado = limpiar_datos(tablas)
    reporte = resultado.reporte

    resumen_global = reporte.resumen_global
    assert resumen_global["filas_antes"] > resumen_global["filas_despues"]
    assert resumen_global["nulos_detectados"] >= 1
    assert resumen_global["nulos_imputados"] >= 1
    assert resumen_global["duplicados_exactos_eliminados"] >= 1
    assert resumen_global["fechas_corregidas"] >= 1
    assert resumen_global["fechas_rechazadas"] >= 1
    assert resumen_global["atipicos_gestionados"] >= 1
    assert resumen_global["nombres_homologados"] >= 1

    # Validar estructura diccionario, JSON y DataFrame
    diccionario = reporte.a_diccionario()
    assert "resumen_global" in diccionario and "por_tabla" in diccionario
    assert "BIOSALUD S.A." in diccionario["por_tabla"]["laboratorio"]["mapeo_nombres"]

    json_texto = reporte.a_json()
    cargado = json.loads(json_texto)
    assert cargado["resumen_global"]["fechas_rechazadas"] == resumen_global["fechas_rechazadas"]

    ruta_json = reporte.guardar_json(tmp_path / "reporte_calidad.json")
    assert ruta_json.is_file()

    df_rep = reporte.a_dataframe()
    columnas_esperadas = {
        "tabla",
        "filas_antes",
        "filas_despues",
        "nulos_detectados",
        "nulos_imputados",
        "duplicados_exactos_eliminados",
        "duplicados_logicos_detectados",
        "fechas_corregidas",
        "fechas_rechazadas",
        "atipicos_gestionados",
        "nombres_homologados",
    }
    assert columnas_esperadas.issubset(set(df_rep.columns))
    assert len(df_rep) == len(tablas)


def test_reporte_contabiliza_nulos_y_atipicos_negativos_en_misma_serie(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["inventario"] = pd.DataFrame(
        [
            {"inventario_id": 1, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-06", "existencias": 50},
            {"inventario_id": 2, "producto_id": 1, "sucursal_id": 1, "fecha": "2025-01-13", "existencias": None},
            {"inventario_id": 3, "producto_id": 2, "sucursal_id": 2, "fecha": "2025-01-06", "existencias": -8},
        ]
    )

    resultado = limpiar_datos(tablas)
    rep_inv = resultado.reporte.por_tabla["inventario"]

    assert rep_inv.nulos_imputados == 1
    assert rep_inv.atipicos_detectados == 1
    assert rep_inv.atipicos_gestionados == 1
    assert list(resultado.tablas["inventario"]["existencias"]) == [50, 50, 0]
