"""Pruebas de integracion extrema a extremo, anti-fuga, cambio de fuente y manejo de errores."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from limpieza_datos import cargar_desde_sql_copy, exportar_a_csv

from robotin_pipeline.cli import main
from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.orquestador import ORDEN_ETAPAS, ejecutar_pipeline

SQL_EJEMPLO = (
    Path(__file__).resolve().parents[2]
    / "base-datos-mcp"
    / "db"
    / "init"
    / "02_datos_ejemplo.sql"
)


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_cambio_de_fuente_sin_modificar_codigo_sql_vs_csv(tmp_path: Path) -> None:
    """Ejecuta el mismo pipeline cambiando de SQL a CSV exclusivamente por configuracion externa."""
    tablas = cargar_desde_sql_copy(SQL_EJEMPLO, esquema="farmacia")
    csv_dir = tmp_path / "fuente_csv"
    exportar_a_csv(tablas, csv_dir)

    cfg_sql = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        models_dir=tmp_path / "models_sql",
        reportes_dir=tmp_path / "rep_sql",
        semilla=42,
        generar_reportes=False,
    )
    cfg_csv = ConfiguracionPipeline(
        fuente_csv_dir=csv_dir,
        models_dir=tmp_path / "models_csv",
        reportes_dir=tmp_path / "rep_csv",
        semilla=42,
        generar_reportes=False,
    )

    res_sql = ejecutar_pipeline(cfg_sql)
    res_csv = ejecutar_pipeline(cfg_csv)

    assert res_sql.orden_ejecutado == [e for e in ORDEN_ETAPAS if e != "reportes"]
    assert res_csv.orden_ejecutado == [e for e in ORDEN_ETAPAS if e != "reportes"]

    # Resultados equivalentes entre ambas fuentes
    assert res_sql.resultados["pronostico"].modelo_activo == res_csv.resultados["pronostico"].modelo_activo
    assert res_sql.resultados["abandono"].metrics_payload["metricas"] == res_csv.resultados["abandono"].metrics_payload["metricas"]
    assert res_sql.resultados["reglas"].metrics_payload["total_reglas"] == res_csv.resultados["reglas"].metrics_payload["total_reglas"]


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_ausencia_de_fuga_de_informacion_futura(tmp_path: Path) -> None:
    """Modificar ventas posteriores a fecha_corte no debe alterar metricas ni predicciones."""
    tablas_base = cargar_desde_sql_copy(SQL_EJEMPLO, esquema="farmacia")
    dir_base = tmp_path / "csv_base"
    dir_futuro = tmp_path / "csv_futuro_alterado"
    exportar_a_csv(tablas_base, dir_base)

    # Alterar dramaticamente las ventas posteriores a 2026-08-31
    tablas_alt = {k: df.copy(deep=True) for k, df in tablas_base.items()}
    venta_alt = tablas_alt["venta"]
    fechas = pd.to_datetime(venta_alt["fecha"], errors="coerce")
    mask_futuro = fechas > pd.Timestamp("2026-08-31 23:59:59")
    assert mask_futuro.any()
    venta_alt.loc[mask_futuro, "total"] = "9999.00"
    # Tambien eliminar la mitad de las ventas futuras y sus detalles
    ids_quitar = set(venta_alt.loc[mask_futuro, "venta_id"].iloc[::2])
    tablas_alt["venta"] = venta_alt[~venta_alt["venta_id"].isin(ids_quitar)].copy()
    tablas_alt["detalle_venta"] = tablas_alt["detalle_venta"][
        ~tablas_alt["detalle_venta"]["venta_id"].isin(ids_quitar)
    ].copy()
    exportar_a_csv(tablas_alt, dir_futuro)

    corte = date(2026, 8, 31)
    cfg_a = ConfiguracionPipeline(
        fuente_csv_dir=dir_base,
        fecha_corte=corte,
        modelo_pronostico="ridge",
        clasificador_abandono="regresion_logistica",
        umbral_abandono=0.5,
        models_dir=tmp_path / "mod_a",
        reportes_dir=tmp_path / "rep_a",
        semilla=42,
        generar_reportes=False,
    )
    cfg_b = ConfiguracionPipeline(
        fuente_csv_dir=dir_futuro,
        fecha_corte=corte,
        modelo_pronostico="ridge",
        clasificador_abandono="regresion_logistica",
        umbral_abandono=0.5,
        models_dir=tmp_path / "mod_b",
        reportes_dir=tmp_path / "rep_b",
        semilla=42,
        generar_reportes=False,
    )

    res_a = ejecutar_pipeline(cfg_a)
    res_b = ejecutar_pipeline(cfg_b)

    assert res_a.resultados["pronostico"].tabla_metricas == res_b.resultados["pronostico"].tabla_metricas
    assert res_a.resultados["abandono"].metrics_payload["metricas"] == res_b.resultados["abandono"].metrics_payload["metricas"]
    assert res_a.resultados["abandono"].metrics_payload["matriz_confusion"] == res_b.resultados["abandono"].metrics_payload["matriz_confusion"]
    assert res_a.resultados["reglas"].rules_payload == res_b.resultados["reglas"].rules_payload


def test_cli_maneja_errores_de_configuracion_y_ejecucion(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Error de configuracion -> codigo de salida 2
    codigo_cfg = main(["--db-url", "invalid://host/db"])
    assert codigo_cfg == 2
    assert "Error de configuracion" in capsys.readouterr().err

    # Error de ejecucion (directorio CSV vacio sin tablas requeridas) -> codigo de salida 1
    csv_vacio = tmp_path / "vacio"
    csv_vacio.mkdir()
    codigo_run = main(
        [
            "--csv-dir",
            str(csv_vacio),
            "--models-dir",
            str(tmp_path / "mod"),
            "--reportes-dir",
            str(tmp_path / "rep"),
        ]
    )
    assert codigo_run == 1
    assert "Error durante la ejecucion del pipeline" in capsys.readouterr().err


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_cli_ejecucion_completa_un_comando_con_config_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg_json = tmp_path / "config.json"
    cfg_json.write_text(
        json.dumps(
            {
                "fuente_sql": str(SQL_EJEMPLO),
                "horizonte_semanas": 4,
                "horizonte_abandono_dias": 60,
                "modelo_pronostico": "auto",
                "clasificador_abandono": "bosque_aleatorio",
                "min_support": 0.01,
                "min_confidence": 0.20,
                "models_dir": str(tmp_path / "models"),
                "reportes_dir": str(tmp_path / "reportes"),
                "semilla": 42,
            }
        ),
        encoding="utf-8",
    )
    codigo = main(["--config", str(cfg_json)])
    assert codigo == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["estado"] == "completado"
    assert [e["nombre"] for e in salida["etapas"]] == list(ORDEN_ETAPAS)
    assert salida["duracion_total_segundos"] < 1200.0
