"""Pruebas para publicacion atomica, rollback ante fallos y generacion de reportes HTML."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.orquestador import ORDEN_ETAPAS, ejecutar_pipeline
from robotin_pipeline.publicador import ErrorPublicacionModelos, publicar_modelos_atomico

SQL_EJEMPLO = (
    Path(__file__).resolve().parents[2]
    / "base-datos-mcp"
    / "db"
    / "init"
    / "02_datos_ejemplo.sql"
)


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_pipeline_completo_publica_artefactos_y_genera_reportes(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    reportes_dir = tmp_path / "reportes"

    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        models_dir=models_dir,
        reportes_dir=reportes_dir,
        semilla=42,
    )
    resultado = ejecutar_pipeline(cfg)

    assert resultado.orden_ejecutado == list(ORDEN_ETAPAS)
    assert (models_dir / "abandono" / "model.onnx").is_file()
    assert (models_dir / "abandono" / "metrics.json").is_file()
    assert (models_dir / "abandono" / "clientes_en_riesgo.json").is_file()
    assert (models_dir / "reglas" / "rules.json").is_file()
    assert (models_dir / "reglas" / "metrics.json").is_file()

    # Verificar que no quedaron directorios temporales de staging o backup
    sobrantes = [p.name for p in models_dir.iterdir() if p.name.startswith(".")]
    assert sobrantes == []

    # Verificar que el reporte consolidado incluye todas las secciones requeridas
    html_text = (reportes_dir / "reporte_pipeline_completo.html").read_text(encoding="utf-8")
    for seccion in (
        "Comparacion Antes y Despues de la Limpieza",
        "Quiebres de Ventas",
        "MAE y RMSE",
        "Decisiones de Compra, Precio y Promocion",
        "Clasificacion de Abandono",
        "Matrices de confusion",
        "Evaluacion del umbral de decision",
        "Clientes en riesgo y propuestas de retencion",
        "Reglas de Asociacion",
        "Evaluacion de recomendaciones contra linea base",
        "data:image/png;base64,",
    ):
        assert seccion in html_text, f"Falta seccion en reporte HTML: {seccion}"

    assert (reportes_dir / "reporte_reglas.html").is_file()
    resumen = json.loads((reportes_dir / "resumen_ejecucion.json").read_text(encoding="utf-8"))
    assert resumen["abandono"]["metricas"]["roc_auc"] >= 0.0
    assert resumen["reglas"]["total_reglas"] > 0


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_publicador_conserva_modelos_anteriores_ante_artefacto_invalido_y_error_de_disco(
    tmp_path: Path,
) -> None:
    models_dir = tmp_path / "models"
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        models_dir=models_dir,
        reportes_dir=tmp_path / "reportes",
        generar_reportes=False,
    )
    resultado = ejecutar_pipeline(cfg)
    res_ab = resultado.resultados["abandono"]
    res_reg = resultado.resultados["reglas"]

    # Guardar huella exacta de los artefactos funcionales previos
    onnx_previo = (models_dir / "abandono" / "model.onnx").read_bytes()
    metrics_ab_previo = (models_dir / "abandono" / "metrics.json").read_text(encoding="utf-8")
    rules_previo = (models_dir / "reglas" / "rules.json").read_text(encoding="utf-8")

    # Caso 1: ONNX corrupto -> debe rechazar sin alterar version previa
    res_ab_roto = replace(res_ab, onnx_bytes=b"bytes_no_onnx")
    with pytest.raises(ErrorPublicacionModelos):
        publicar_modelos_atomico(models_dir, res_ab_roto, res_reg)

    assert (models_dir / "abandono" / "model.onnx").read_bytes() == onnx_previo
    assert (models_dir / "abandono" / "metrics.json").read_text(encoding="utf-8") == metrics_ab_previo
    assert (models_dir / "reglas" / "rules.json").read_text(encoding="utf-8") == rules_previo

    # Caso 2: Error simulado justo antes del intercambio -> debe conservar version previa y limpiar staging
    def fallar_en_swap(_staging: Path) -> None:
        raise OSError("Fallo simulado durante intercambio")

    with pytest.raises(ErrorPublicacionModelos, match="Fallo simulado"):
        publicar_modelos_atomico(models_dir, res_ab, res_reg, hook_pre_swap=fallar_en_swap)

    assert (models_dir / "abandono" / "model.onnx").read_bytes() == onnx_previo
    assert (models_dir / "reglas" / "rules.json").read_text(encoding="utf-8") == rules_previo
    assert [p.name for p in models_dir.iterdir() if p.name.startswith(".")] == []
