"""Pruebas integrales del pipeline, idempotencia, no mutacion y datos de ejemplo."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from limpieza_datos import (
    ConfiguracionLimpieza,
    cargar_desde_csv,
    cargar_desde_postgresql,
    cargar_desde_sql_copy,
    exportar_a_csv,
    limpiar_datos,
)


def test_no_muta_tablas_originales_y_conserva_datos_limpios(tablas_limpias_base):
    copia_original = {k: v.copy(deep=True) for k, v in tablas_limpias_base.items()}

    resultado = limpiar_datos(tablas_limpias_base)

    # Los DataFrames de entrada no deben modificarse
    for nombre, df_orig in copia_original.items():
        assert_frame_equal(tablas_limpias_base[nombre], df_orig)

    # Sobre datos limpios no debe haber perdidas ni correcciones indebidas
    resumen = resultado.reporte.resumen_global
    assert resultado.violaciones_integridad == []
    assert resumen["filas_eliminadas"] == 0
    assert resumen["nulos_imputados"] == 0
    assert resumen["nulos_descartados"] == 0
    assert resumen["duplicados_detectados_total"] == 0
    assert resumen["fechas_corregidas"] == 0
    assert resumen["fechas_rechazadas"] == 0
    assert resumen["atipicos_gestionados"] == 0
    assert resumen["nombres_homologados"] == 0
    assert resumen["totales_venta_recalculados"] == 0


def test_idempotencia_en_segunda_ejecucion_sobre_datos_sucios(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}

    tablas["laboratorio"] = pd.concat(
        [
            tablas["laboratorio"],
            pd.DataFrame([{"laboratorio_id": 9, "nombre": "BIOSALUD S.A.", "tipo": "marca"}]),
        ],
        ignore_index=True,
    )
    tablas["producto"].loc[0, "laboratorio_id"] = 9
    tablas["producto"].loc[0, "costo"] = None
    tablas["sucursal"].loc[0, "fecha_apertura"] = "15-01-2018"
    tablas["venta"] = pd.concat(
        [
            tablas["venta"],
            pd.DataFrame(
                [
                    # Duplicado logico de venta 101
                    {
                        "venta_id": 901,
                        "fecha": "10/01/2025 09:15:30",
                        "sucursal_id": 1,
                        "cliente_id": 1,
                        "total": 50.00,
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
                        "detalle_id": 9001,
                        "venta_id": 901,
                        "producto_id": 1,
                        "cantidad": 2,
                        "precio_unitario": 25.00,
                        "descuento": 0.00,
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    tablas["inventario"].loc[0, "existencias"] = -4

    primera = limpiar_datos(tablas)
    assert primera.violaciones_integridad == []
    assert primera.reporte.resumen_global["duplicados_logicos_eliminados"] >= 1

    segunda = limpiar_datos(primera.tablas)
    res_segunda = segunda.reporte.resumen_global

    assert segunda.violaciones_integridad == []
    assert res_segunda["filas_eliminadas"] == 0
    assert res_segunda["nulos_imputados"] == 0
    assert res_segunda["nulos_descartados"] == 0
    assert res_segunda["duplicados_detectados_total"] == 0
    assert res_segunda["fechas_corregidas"] == 0
    assert res_segunda["fechas_rechazadas"] == 0
    assert res_segunda["atipicos_gestionados"] == 0
    assert res_segunda["nombres_homologados"] == 0
    assert res_segunda["totales_venta_recalculados"] == 0

    for nombre in primera.tablas:
        assert_frame_equal(primera.tablas[nombre], segunda.tablas[nombre])


def test_exportar_y_recargar_desde_csv_es_idempotente(tablas_limpias_base, tmp_path):
    primera = limpiar_datos(tablas_limpias_base)
    exportar_a_csv(primera.tablas, tmp_path)

    recargadas = cargar_desde_csv(tmp_path)
    assert set(recargadas.keys()) == set(tablas_limpias_base.keys())

    segunda = limpiar_datos(recargadas)
    res = segunda.reporte.resumen_global
    assert segunda.violaciones_integridad == []
    assert res["filas_eliminadas"] == 0
    assert res["fechas_corregidas"] == 0
    assert res["fechas_rechazadas"] == 0
    assert res["atipicos_gestionados"] == 0
    assert res["nombres_homologados"] == 0


def test_compatibilidad_con_datos_ejemplo_oficiales_del_repositorio():
    ruta_sql = (
        Path(__file__).resolve().parents[2]
        / "base-datos-mcp"
        / "db"
        / "init"
        / "02_datos_ejemplo.sql"
    )
    if not ruta_sql.is_file():
        pytest.skip("El volcado de ejemplo no esta disponible en esta ruta relativa.")

    tablas = cargar_desde_sql_copy(ruta_sql)
    assert len(tablas) == 14

    primera = limpiar_datos(tablas)
    res = primera.reporte.resumen_global

    assert primera.violaciones_integridad == []
    assert res["filas_eliminadas"] == 0
    assert res["nulos_imputados"] == 0
    assert res["nulos_descartados"] == 0
    assert res["duplicados_detectados_total"] == 0
    assert res["fechas_corregidas"] == 0
    assert res["fechas_rechazadas"] == 0
    assert res["atipicos_gestionados"] == 0
    assert res["nombres_homologados"] == 0
    assert res["totales_venta_recalculados"] == 0

    segunda = limpiar_datos(primera.tablas)
    assert segunda.reporte.resumen_global["filas_eliminadas"] == 0
    for nombre in primera.tablas:
        assert_frame_equal(primera.tablas[nombre], segunda.tablas[nombre])


def test_subconjunto_de_tablas_y_tablas_vacias_funcionan_sin_errores(tablas_limpias_base):
    subconjunto = {
        "sucursal": tablas_limpias_base["sucursal"].copy(),
        "producto": tablas_limpias_base["producto"].copy(),
        "venta": tablas_limpias_base["venta"].iloc[0:0].copy(),
        "detalle_venta": tablas_limpias_base["detalle_venta"].iloc[0:0].copy(),
    }

    resultado = limpiar_datos(subconjunto)

    assert resultado.violaciones_integridad == []
    assert set(resultado.tablas.keys()) == set(subconjunto.keys())
    assert len(resultado.tablas["venta"]) == 0
    assert resultado.reporte.resumen_global["filas_eliminadas"] == 0


def test_idempotencia_con_estrategia_eliminar_atipicos(tablas_limpias_base):
    tablas = {k: v.copy() for k, v in tablas_limpias_base.items()}
    tablas["inventario"].loc[0, "existencias"] = -10
    cfg = ConfiguracionLimpieza(estrategia_atipicos="eliminar")

    primera = limpiar_datos(tablas, cfg)
    assert len(primera.tablas["inventario"]) == 2
    assert primera.violaciones_integridad == []

    segunda = limpiar_datos(primera.tablas, cfg)
    assert segunda.reporte.resumen_global["filas_eliminadas"] == 0
    assert segunda.reporte.resumen_global["atipicos_gestionados"] == 0
    for nombre in primera.tablas:
        assert_frame_equal(primera.tablas[nombre], segunda.tablas[nombre])


def test_cargador_postgresql_solo_lectura_y_validaciones_configuracion():
    consultas: list[str] = []

    class CursorFalso:
        description = [("laboratorio_id",), ("nombre",), ("tipo",)]

        def execute(self, sql: str) -> None:
            consultas.append(sql)

        def fetchall(self):
            return [(1, "BioSalud", "marca")]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class ConexionFalsa:
        def cursor(self):
            return CursorFalso()

    tablas = cargar_desde_postgresql(ConexionFalsa(), tablas=["laboratorio"])
    assert consultas == ['SELECT * FROM "farmacia"."laboratorio"']
    assert len(tablas["laboratorio"]) == 1

    with pytest.raises(ValueError):
        cargar_desde_postgresql(ConexionFalsa(), tablas=["tabla_inexistente"])

    with pytest.raises(ValueError):
        ConfiguracionLimpieza(estrategia_atipicos="invalida")

    with pytest.raises(ValueError):
        ConfiguracionLimpieza(umbral_similitud_laboratorio=0.2)
