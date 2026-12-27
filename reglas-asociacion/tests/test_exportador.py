from __future__ import annotations

import json
from pathlib import Path

import pytest

from reglas_asociacion.exportador import (
    exportar_artefactos_atomico,
    generar_reporte_html,
    validar_contrato_artefactos,
)


def _payloads_validos() -> tuple[dict, dict]:
    rules = {
        "version": "1.0.0",
        "fecha_corte": "2026-11-30",
        "reglas": [
            {
                "antecedents": [{"producto_id": 1, "nombre": "A", "presentacion": "x10"}],
                "consequents": [{"producto_id": 2, "nombre": "B", "presentacion": "x20"}],
                "support": 0.05,
                "confidence": 0.6,
                "lift": 2.5,
            }
        ],
    }
    metrics = {
        "version": "1.0.0",
        "fecha_corte": "2026-11-30",
        "algoritmo": "fpgrowth",
        "total_transacciones": 100,
        "total_reglas": 1,
        "parametros": {"min_support": 0.01, "min_confidence": 0.2, "min_lift": 1.0},
    }
    return rules, metrics


def test_exportar_atomico_y_html_sin_temporales(tmp_path: Path) -> None:
    rules, metrics = _payloads_validos()
    r_rules, r_metrics = exportar_artefactos_atomico(tmp_path / "reglas", rules, metrics)
    assert r_rules.is_file()
    assert r_metrics.is_file()
    assert not list((tmp_path / "reglas").glob("*.tmp"))
    assert json.loads(r_rules.read_text(encoding="utf-8")) == rules

    r_html = generar_reporte_html(tmp_path / "reporte.html", rules, metrics)
    contenido = r_html.read_text(encoding="utf-8")
    assert "Módulo 12" in contenido
    assert "2.500" in contenido


def test_validar_contrato_rechaza_lift_le_1_e_interseccion() -> None:
    rules, metrics = _payloads_validos()
    rules["reglas"][0]["lift"] = 1.0
    with pytest.raises(ValueError, match="lift"):
        validar_contrato_artefactos(rules, metrics)

    rules, metrics = _payloads_validos()
    rules["reglas"][0]["consequents"][0]["producto_id"] = 1
    with pytest.raises(ValueError, match="simultáneamente"):
        validar_contrato_artefactos(rules, metrics)

    rules, metrics = _payloads_validos()
    metrics["fecha_corte"] = "30/11/2026"
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        validar_contrato_artefactos(rules, metrics)
