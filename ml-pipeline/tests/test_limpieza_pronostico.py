"""Pruebas de integracion para las etapas de limpieza y pronostico de demanda."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.etapa_limpieza import ejecutar_etapa_limpieza
from robotin_pipeline.etapa_pronostico import ejecutar_etapa_pronostico

SQL_EJEMPLO = (
    Path(__file__).resolve().parents[2]
    / "base-datos-mcp"
    / "db"
    / "init"
    / "02_datos_ejemplo.sql"
)


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_etapa_limpieza_y_pronostico_sobre_datos_oficiales(tmp_path: Path) -> None:
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        horizonte_semanas=4,
        modelo_pronostico="auto",
        reportes_dir=tmp_path / "rep",
        models_dir=tmp_path / "mod",
        semilla=42,
        generar_reportes=True,
    )
    res_limp, det_limp = ejecutar_etapa_limpieza(cfg)
    assert det_limp["tablas_procesadas"] >= 11
    assert res_limp.reporte_dict["resumen_global"]["filas_despues"] > 0

    res_pron, det_pron = ejecutar_etapa_pronostico(res_limp.tablas_limpias, cfg)
    assert res_pron.modelo_activo in {"ridge", "poisson", "random_forest", "gradient_boosting"}
    assert len(res_pron.tabla_metricas) == 6
    assert any(m["clave"].startswith("linea_base_") for m in res_pron.tabla_metricas)
    assert res_pron.semana_fin_train < res_pron.semanas_test[0]
    assert len(res_pron.semanas_test) == 4
    assert len(res_pron.decisiones_comerciales) >= 2
    assert det_pron["rmse"] >= 0.0
    assert "comparacion_regresion" in res_pron.graficas_base64
    assert "pronostico_demanda" in res_pron.graficas_base64


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_pronostico_respeta_modelo_explicito_y_fecha_corte_sin_fuga(tmp_path: Path) -> None:
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        fecha_corte=pd.Timestamp("2026-06-30").date(),
        horizonte_semanas=4,
        modelo_pronostico="ridge",
        reportes_dir=tmp_path / "rep",
        models_dir=tmp_path / "mod",
        generar_reportes=False,
    )
    res_limp, _ = ejecutar_etapa_limpieza(cfg)
    res_pron, _ = ejecutar_etapa_pronostico(res_limp.tablas_limpias, cfg)

    assert res_pron.modelo_activo == "ridge"
    assert res_pron.fecha_corte_efectiva <= pd.Timestamp("2026-06-30").date()
    assert max(res_pron.semanas_test) <= res_pron.fecha_corte_efectiva
    assert res_pron.semana_fin_train < min(res_pron.semanas_test)
