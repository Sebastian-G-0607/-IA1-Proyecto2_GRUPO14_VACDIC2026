"""Pruebas de integracion para clasificacion de abandono y reglas de asociacion."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime as ort
import pytest

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.etapa_abandono import CHURN_FEATURE_CATALOG, ejecutar_etapa_abandono
from robotin_pipeline.etapa_limpieza import ejecutar_etapa_limpieza
from robotin_pipeline.etapa_reglas import ejecutar_etapa_reglas

SQL_EJEMPLO = (
    Path(__file__).resolve().parents[2]
    / "base-datos-mcp"
    / "db"
    / "init"
    / "02_datos_ejemplo.sql"
)


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
@pytest.mark.parametrize(
    "clasificador",
    ["regresion_logistica", "arbol_decision", "bosque_aleatorio"],
)
def test_abandono_exporta_onnx_compatible_para_todos_los_clasificadores(
    tmp_path: Path,
    clasificador: str,
) -> None:
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        clasificador_abandono=clasificador,
        umbral_abandono=0.45,
        horizonte_abandono_dias=60,
        reportes_dir=tmp_path / "rep",
        models_dir=tmp_path / "mod",
        semilla=42,
        generar_reportes=(clasificador == "bosque_aleatorio"),
    )
    res_limp, _ = ejecutar_etapa_limpieza(cfg)
    res_ab, det_ab = ejecutar_etapa_abandono(res_limp.tablas_limpias, cfg)

    assert res_ab.clasificador_elegido == clasificador
    assert res_ab.umbral_elegido == pytest.approx(0.45)
    assert all(f < res_ab.fecha_corte_test for f in res_ab.fechas_corte_train)
    assert res_ab.fecha_corte_test < res_ab.fecha_corte_efectiva
    assert det_ab["tamano_onnx_bytes"] > 0

    # Validar contrato exacto requerido por marketing-mcp
    m = res_ab.metrics_payload
    assert m["feature_names"] == list(CHURN_FEATURE_CATALOG)
    assert set(m["feature_means"].keys()) == set(CHURN_FEATURE_CATALOG)
    assert 0.0 < m["umbral"] < 1.0
    assert set(m["metricas"].keys()) == {"roc_auc", "pr_auc", "f1", "precision", "recall"}
    assert set(m["matriz_confusion"].keys()) == {"tn", "fp", "fn", "tp"}
    assert len(m["comparacion_modelos"]) == 4

    # Validar inferencia real con onnxruntime [N, F] float32 -> [N, 2] float32
    sesion = ort.InferenceSession(res_ab.onnx_bytes)
    nombre_entrada = sesion.get_inputs()[0].name
    muestra = np.array([[m["feature_means"][f] for f in CHURN_FEATURE_CATALOG]], dtype=np.float32)
    salidas = sesion.run(None, {nombre_entrada: muestra})
    prob_tensor = next(
        (arr for arr in salidas if isinstance(arr, np.ndarray) and arr.ndim == 2 and arr.shape == (1, 2)),
        None,
    )
    assert prob_tensor is not None
    assert prob_tensor.dtype == np.float32
    assert np.isclose(prob_tensor[0].sum(), 1.0, atol=1e-4)


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_etapa_reglas_parametrizable_sobre_datos_limpios(tmp_path: Path) -> None:
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        min_support=0.01,
        min_confidence=0.20,
        min_lift=1.0,
        algoritmo_reglas="fpgrowth",
        reportes_dir=tmp_path / "rep",
        models_dir=tmp_path / "mod",
        generar_reportes=False,
    )
    res_limp, _ = ejecutar_etapa_limpieza(cfg)
    res_reg, det_reg = ejecutar_etapa_reglas(res_limp.tablas_limpias, cfg)

    assert det_reg["total_transacciones"] > 0
    assert det_reg["total_reglas"] > 0
    assert res_reg.metrics_payload["parametros"]["min_support"] == pytest.approx(0.01)
    assert res_reg.metrics_payload["parametros"]["min_confidence"] == pytest.approx(0.20)
    assert all(r["lift"] > 1.0 for r in res_reg.rules_payload["reglas"])
    assert res_reg.metrics_payload["evaluacion_temporal"]["evaluado"] is True
