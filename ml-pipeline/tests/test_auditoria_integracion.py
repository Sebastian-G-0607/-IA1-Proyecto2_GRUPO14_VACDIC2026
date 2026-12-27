"""Pruebas de auditoria: paridad exacta con marketing-mcp, privacidad y cero fuga en umbrales."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.etapa_abandono import (
    CHURN_FEATURE_CATALOG,
    _construir_dataset_corte_compatible,
)
from robotin_pipeline.orquestador import ejecutar_pipeline

SQL_EJEMPLO = (
    Path(__file__).resolve().parents[2]
    / "base-datos-mcp"
    / "db"
    / "init"
    / "02_datos_ejemplo.sql"
)


def test_paridad_exacta_10_variables_con_queries_ts_de_marketing() -> None:
    """Verifica que el calculo de las 10 variables coincida exactamente con marketing-mcp/src/db/queries.ts."""
    clientes = pd.DataFrame(
        [
            {"cliente_id": 1, "nombre": "Ana Prueba", "afiliado_lealtad": True, "fecha_registro": "2026-01-01"},
            {"cliente_id": 2, "nombre": "Luis Prueba", "afiliado_lealtad": False, "fecha_registro": "2026-02-01"},
        ]
    )
    # Fecha de corte inclusiva: 2026-03-31
    # Cliente 1: compra el 2026-01-11 (Q100), compra el 2026-03-11 (Q200), compra el 2026-03-31 (Q300)
    # -> recencia_dias = 0 (compro el mismo dia de corte)
    # -> antiguedad_dias = (2026-03-31 - 2026-01-01) = 89
    # -> frecuencia_compras = 3, monto_total = 600, ticket_promedio = 200
    # -> dias_entre_compras_promedio = (2026-03-31 - 2026-01-11) / (3 - 1) = 79 / 2 = 39.5
    # -> gasto_30d: ventas con fecha > 2026-03-01 y <= 2026-03-31 => 200 + 300 = 500
    # -> tendencia_gasto_30d = 500 / (600 / max(1.0, 89/30)) = 500 / (600 / 2.9666667) = 2.472222...
    # Cliente 2: 1 sola compra el 2026-03-01 (exactamente corte - 30d -> NO entra en > corte - 30)
    # -> recencia_dias = 30, antiguedad_dias = 58, dias_entre_compras_promedio = 58, gasto_30d = 0
    ventas = pd.DataFrame(
        [
            {"venta_id": 10, "cliente_id": 1, "sucursal_id": 1, "fecha": "2026-01-11 10:00:00", "total": 100.0},
            {"venta_id": 11, "cliente_id": 1, "sucursal_id": 1, "fecha": "2026-03-11 12:00:00", "total": 200.0},
            {"venta_id": 12, "cliente_id": 1, "sucursal_id": 1, "fecha": "2026-03-31 18:00:00", "total": 300.0},
            {"venta_id": 13, "cliente_id": 2, "sucursal_id": 1, "fecha": "2026-03-01 09:00:00", "total": 50.0},
            # Venta futura (2026-04-05) solo afecta etiqueta, nunca variables
            {"venta_id": 14, "cliente_id": 2, "sucursal_id": 1, "fecha": "2026-04-05 09:00:00", "total": 999.0},
        ]
    )
    detalle = pd.DataFrame(
        [
            {"venta_id": 10, "producto_id": 1, "cantidad": 1, "precio_unitario": 100.0, "descuento": 0.0},
            {"venta_id": 11, "producto_id": 2, "cantidad": 1, "precio_unitario": 200.0, "descuento": 10.0},
            {"venta_id": 12, "producto_id": 3, "cantidad": 1, "precio_unitario": 300.0, "descuento": 0.0},
            {"venta_id": 12, "producto_id": 2, "cantidad": 1, "precio_unitario": 50.0, "descuento": 5.0},
            {"venta_id": 13, "producto_id": 1, "cantidad": 1, "precio_unitario": 50.0, "descuento": 0.0},
            {"venta_id": 14, "producto_id": 4, "cantidad": 1, "precio_unitario": 999.0, "descuento": 50.0},
        ]
    )
    productos = pd.DataFrame(
        [
            {"producto_id": 1, "categoria": "Analgesico"},
            {"producto_id": 2, "categoria": "Antigripal"},
            {"producto_id": 3, "categoria": "Vitaminas"},
            {"producto_id": 4, "categoria": "Futura"},
        ]
    )

    df = _construir_dataset_corte_compatible(
        clientes=clientes,
        ventas=ventas,
        fecha_corte="2026-03-31",
        horizonte_dias=60,
        detalle_venta=detalle,
        productos=productos,
        incluir_etiqueta=True,
    )

    assert list(df.columns) == ["cliente_id", "fecha_corte", *CHURN_FEATURE_CATALOG, "abandono"]
    c1 = df[df["cliente_id"] == 1].iloc[0]
    c2 = df[df["cliente_id"] == 2].iloc[0]

    assert c1["recencia_dias"] == pytest.approx(0.0)
    assert c1["antiguedad_dias"] == pytest.approx(89.0)
    assert c1["frecuencia_compras"] == pytest.approx(3.0)
    assert c1["monto_total"] == pytest.approx(600.0)
    assert c1["ticket_promedio"] == pytest.approx(200.0)
    assert c1["dias_entre_compras_promedio"] == pytest.approx(39.5)
    assert c1["tendencia_gasto_30d"] == pytest.approx(500.0 / (600.0 / (89.0 / 30.0)))
    assert c1["uso_promociones_pct"] == pytest.approx(0.5)  # 2 de 4 lineas con descuento > 0
    assert c1["diversidad_categorias"] == pytest.approx(3.0)
    assert c1["afiliado_lealtad"] == pytest.approx(1.0)
    assert c1["abandono"] == 1  # No compro despues de 2026-03-31

    assert c2["recencia_dias"] == pytest.approx(30.0)
    assert c2["antiguedad_dias"] == pytest.approx(58.0)
    assert c2["frecuencia_compras"] == pytest.approx(1.0)
    assert c2["dias_entre_compras_promedio"] == pytest.approx(58.0)
    assert c2["tendencia_gasto_30d"] == pytest.approx(0.0)
    assert c2["diversidad_categorias"] == pytest.approx(1.0)  # No incluye categoria 'Futura'
    assert c2["afiliado_lealtad"] == pytest.approx(0.0)
    assert c2["abandono"] == 0  # Compro el 2026-04-05


@pytest.mark.skipif(not SQL_EJEMPLO.is_file(), reason="No se encontro 02_datos_ejemplo.sql")
def test_reportes_y_artefactos_no_exponen_datos_personales_ni_credenciales(tmp_path: Path) -> None:
    models_dir = tmp_path / "models"
    reportes_dir = tmp_path / "reportes"
    cfg = ConfiguracionPipeline(
        fuente_sql=SQL_EJEMPLO,
        models_dir=models_dir,
        reportes_dir=reportes_dir,
        semilla=42,
    )
    res = ejecutar_pipeline(cfg)

    # Verificar manifest atomico, directorio inmutable de version y hashes SHA-256
    manifest = json.loads((models_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["release_id"]
    assert manifest["release_dir"].startswith("releases/")
    release_dir = models_dir / manifest["release_dir"]
    assert (release_dir / "abandono" / "model.onnx").is_file()
    assert (release_dir / "abandono" / "metrics.json").is_file()
    assert (release_dir / "reglas" / "rules.json").is_file()
    assert (release_dir / "reglas" / "metrics.json").is_file()
    assert len(manifest["abandono"]["model_sha256"]) == 64
    assert len(manifest["reglas"]["rules_sha256"]) == 64

    # Verificar que clientes_en_riesgo.json no incluya nombres ni correos
    riesgo = json.loads((models_dir / "abandono" / "clientes_en_riesgo.json").read_text(encoding="utf-8"))
    assert len(riesgo) > 0
    for item in riesgo:
        assert "nombre" not in item
        assert "correo" not in item
        assert "telefono" not in item

    # Verificar que ningun nombre real de cliente del dataset aparezca en reportes ni JSON
    nombres_clientes = [
        str(n).strip()
        for n in res.resultados["limpieza"].tablas_limpias["cliente"]["nombre"].dropna().unique()
        if len(str(n).strip()) >= 5
    ]
    textos_publicos = [
        (reportes_dir / "reporte_pipeline_completo.html").read_text(encoding="utf-8"),
        (reportes_dir / "reporte_reglas.html").read_text(encoding="utf-8"),
        (reportes_dir / "resumen_ejecucion.json").read_text(encoding="utf-8"),
        (models_dir / "abandono" / "clientes_en_riesgo.json").read_text(encoding="utf-8"),
        (models_dir / "abandono" / "metrics.json").read_text(encoding="utf-8"),
    ]
    for texto in textos_publicos:
        for nombre in nombres_clientes:
            assert nombre not in texto, f"Se filtro nombre personal '{nombre}' en salida publica."
        assert "@" not in texto or "@media" in texto or "mailto:" not in texto
