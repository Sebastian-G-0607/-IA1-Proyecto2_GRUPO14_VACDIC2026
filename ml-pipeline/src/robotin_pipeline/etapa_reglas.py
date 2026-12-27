"""Etapa de mineria de reglas de asociacion reutilizando reglas-asociacion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

import pandas as pd
from reglas_asociacion.cli import ejecutar_pipeline_reglas

from robotin_pipeline.config import ConfiguracionPipeline


@dataclass(frozen=True)
class ResultadoEtapaReglas:
    """Salida estructurada de la etapa de reglas de asociacion."""

    fecha_corte: str
    algoritmo: str
    rules_payload: dict[str, Any]
    metrics_payload: dict[str, Any]


def ejecutar_etapa_reglas(
    tablas_limpias: Mapping[str, pd.DataFrame],
    config: ConfiguracionPipeline,
) -> tuple[ResultadoEtapaReglas, dict[str, Any]]:
    """Ejecuta el modulo reglas-asociacion directamente sobre las tablas limpias."""
    fecha_corte_str = config.fecha_corte.isoformat() if config.fecha_corte else None
    version = f"2.0.0-{fecha_corte_str}" if fecha_corte_str else "2.0.0"

    resultado = ejecutar_pipeline_reglas(
        tablas=tablas_limpias,
        fecha_corte=fecha_corte_str,
        algoritmo=config.algoritmo_reglas,  # type: ignore[arg-type]
        nivel="producto",
        min_support=config.min_support,
        min_confidence=config.min_confidence,
        min_lift=config.min_lift,
        version=version,
        salida_dir=None,
        reporte_html=None,
    )

    rules_payload = resultado["rules"]
    metrics_payload = resultado["metrics"]

    salida = ResultadoEtapaReglas(
        fecha_corte=str(metrics_payload["fecha_corte"]),
        algoritmo=str(metrics_payload["algoritmo"]),
        rules_payload=rules_payload,
        metrics_payload=metrics_payload,
    )
    ev = metrics_payload.get("evaluacion_temporal", {})
    detalle = {
        "algoritmo": salida.algoritmo,
        "fecha_corte": salida.fecha_corte,
        "total_transacciones": int(metrics_payload.get("total_transacciones", 0)),
        "total_reglas": int(metrics_payload.get("total_reglas", 0)),
        "propuestas_comerciales": len(metrics_payload.get("propuestas_comerciales", [])),
        "evaluacion_temporal_disponible": bool(ev.get("evaluado", False)),
    }
    return salida, detalle
