"""Validación de contrato y exportación atómica hacia models/reglas/ y reporte HTML."""

from __future__ import annotations

import html
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

_PATRON_FECHA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _validar_ref_producto(ref: dict[str, Any], etiqueta: str) -> None:
    pid = ref.get("producto_id")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        raise ValueError(f"{etiqueta}.producto_id debe ser entero positivo: {pid!r}")
    nombre = ref.get("nombre")
    if not isinstance(nombre, str) or not nombre.strip():
        raise ValueError(f"{etiqueta}.nombre debe ser texto no vacío: {nombre!r}")
    presentacion = ref.get("presentacion")
    if not isinstance(presentacion, str):
        raise ValueError(f"{etiqueta}.presentacion debe ser str: {presentacion!r}")


def validar_contrato_artefactos(
    rules_payload: dict[str, Any],
    metrics_payload: dict[str, Any],
) -> None:
    """Verifica el esquema exacto requerido por marketing-mcp (associationRules.ts)."""
    for nombre, payload in (("rules.json", rules_payload), ("metrics.json", metrics_payload)):
        version = payload.get("version")
        if not isinstance(version, str) or not version.strip():
            raise ValueError(f"{nombre}: 'version' debe ser texto no vacío.")
        fecha_corte = payload.get("fecha_corte")
        if not isinstance(fecha_corte, str) or not _PATRON_FECHA_ISO.fullmatch(fecha_corte):
            raise ValueError(f"{nombre}: 'fecha_corte' debe tener formato YYYY-MM-DD.")

    reglas = rules_payload.get("reglas")
    if not isinstance(reglas, list):
        raise ValueError("rules.json: 'reglas' debe ser una lista.")

    for idx, regla in enumerate(reglas):
        ants = regla.get("antecedents")
        cons = regla.get("consequents")
        if not isinstance(ants, list) or not ants:
            raise ValueError(f"rules.json regla[{idx}]: 'antecedents' debe ser lista no vacía.")
        if not isinstance(cons, list) or not cons:
            raise ValueError(f"rules.json regla[{idx}]: 'consequents' debe ser lista no vacía.")
        for item in ants:
            _validar_ref_producto(item, f"regla[{idx}].antecedents")
        for item in cons:
            _validar_ref_producto(item, f"regla[{idx}].consequents")

        ant_ids = {item["producto_id"] for item in ants}
        cons_ids = {item["producto_id"] for item in cons}
        if ant_ids.intersection(cons_ids):
            raise ValueError(
                f"rules.json regla[{idx}]: producto presente en antecedents y consequents simultáneamente."
            )

        sup = regla.get("support")
        conf = regla.get("confidence")
        lift = regla.get("lift")
        if not (isinstance(sup, (int, float)) and 0.0 < float(sup) <= 1.0):
            raise ValueError(f"rules.json regla[{idx}]: support inválido ({sup!r}).")
        if not (isinstance(conf, (int, float)) and 0.0 < float(conf) <= 1.0):
            raise ValueError(f"rules.json regla[{idx}]: confidence inválida ({conf!r}).")
        if not (isinstance(lift, (int, float)) and float(lift) > 1.0):
            raise ValueError(f"rules.json regla[{idx}]: lift debe ser > 1.0 ({lift!r}).")

    algoritmo = metrics_payload.get("algoritmo")
    if not isinstance(algoritmo, str) or not algoritmo.strip():
        raise ValueError("metrics.json: 'algoritmo' debe ser texto no vacío.")
    for campo_int in ("total_transacciones", "total_reglas"):
        val = metrics_payload.get(campo_int)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ValueError(f"metrics.json: '{campo_int}' debe ser entero >= 0.")

    params = metrics_payload.get("parametros")
    if not isinstance(params, dict):
        raise ValueError("metrics.json: 'parametros' debe ser un objeto.")
    for campo_prob in ("min_support", "min_confidence"):
        val = params.get(campo_prob)
        if not (isinstance(val, (int, float)) and 0.0 < float(val) <= 1.0):
            raise ValueError(f"metrics.json: parametros.{campo_prob} inválido ({val!r}).")
    min_lift = params.get("min_lift")
    if not (isinstance(min_lift, (int, float)) and float(min_lift) > 0.0):
        raise ValueError(f"metrics.json: parametros.min_lift inválido ({min_lift!r}).")


def _escribir_texto_atomico(destino: Path, contenido: str) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destino.parent,
            prefix=f".{destino.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(contenido)
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(tmp_path, destino)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def exportar_artefactos_atomico(
    salida_dir: Path,
    rules_payload: dict[str, Any],
    metrics_payload: dict[str, Any],
) -> tuple[Path, Path]:
    """Valida y escribe atómicamente rules.json y metrics.json en salida_dir."""
    validar_contrato_artefactos(rules_payload, metrics_payload)
    destino = Path(salida_dir)
    destino.mkdir(parents=True, exist_ok=True)

    ruta_rules = destino / "rules.json"
    ruta_metrics = destino / "metrics.json"

    _escribir_texto_atomico(
        ruta_rules,
        json.dumps(rules_payload, indent=2, ensure_ascii=False) + "\n",
    )
    _escribir_texto_atomico(
        ruta_metrics,
        json.dumps(metrics_payload, indent=2, ensure_ascii=False) + "\n",
    )
    return ruta_rules, ruta_metrics


def generar_reporte_html(
    ruta_salida: Path,
    rules_payload: dict[str, Any],
    metrics_payload: dict[str, Any],
) -> Path:
    """Genera un reporte HTML autocontenido para revisión y defensa en vivo."""
    e = html.escape
    filas_reglas = "".join(
        "<tr>"
        f"<td>{e(' + '.join(a['nombre'] for a in r['antecedents']))}</td>"
        f"<td>{e(' + '.join(c['nombre'] for c in r['consequents']))}</td>"
        f"<td>{r['support']:.4f}</td>"
        f"<td>{r['confidence']:.4f}</td>"
        f"<td><strong>{r['lift']:.3f}</strong></td>"
        "</tr>"
        for r in rules_payload["reglas"]
    ) or "<tr><td colspan='5'>Sin reglas que superen los umbrales configurados.</td></tr>"

    ev = metrics_payload.get("evaluacion_temporal", {})
    seccion_eval = ""
    if ev.get("evaluado"):
        k = ev["k"]
        base = ev["linea_base_mas_vendidos"]
        puras = ev["reglas_puras"]
        hib = ev["recomendador_hibrido"]
        comp = ev["comparacion_hibrido_vs_baseline"]
        seg = ev["validacion_seguridad_cliente"]
        mejora_txt = (
            f"{comp[f'mejora_hit_rate_at_{k}_pct']:+.2f}%"
            if comp[f"mejora_hit_rate_at_{k}_pct"] is not None
            else "N/A (baseline=0)"
        )
        seccion_eval = f"""
        <section>
          <h2>Evaluación Temporal ({e(ev['fecha_corte_train'])} → {e(ev['fecha_fin_test'])})</h2>
          <p>Canastas multilínea en test: <strong>{ev['canastas_test_multilinea']}</strong> |
             Mejora Hit@{k} híbrido vs baseline: <strong>{mejora_txt}</strong> |
             Productos con receta recomendados a cliente: <strong>{seg['productos_receta_recomendados']}</strong> |
             Sin stock recomendados a cliente: <strong>{seg['productos_sin_stock_recomendados']}</strong></p>
          <table>
            <thead><tr><th>Estrategia</th><th>Hit@1</th><th>Hit@3</th><th>Hit@{k}</th><th>P@{k}</th><th>R@{k}</th><th>MRR@{k}</th></tr></thead>
            <tbody>
              <tr><td>Línea base (más vendidos)</td><td>{base['hit_rate_at_1']:.4f}</td><td>{base['hit_rate_at_3']:.4f}</td><td>{base[f'hit_rate_at_{k}']:.4f}</td><td>{base[f'precision_at_{k}']:.4f}</td><td>{base[f'recall_at_{k}']:.4f}</td><td>{base[f'mrr_at_{k}']:.4f}</td></tr>
              <tr><td>Reglas puras (cob. {puras['cobertura_consultas']*100:.1f}%)</td><td>{puras['hit_rate_at_1']:.4f}</td><td>{puras['hit_rate_at_3']:.4f}</td><td>{puras[f'hit_rate_at_{k}']:.4f}</td><td>{puras[f'precision_at_{k}']:.4f}</td><td>{puras[f'recall_at_{k}']:.4f}</td><td>{puras[f'mrr_at_{k}']:.4f}</td></tr>
              <tr><td><strong>Recomendador híbrido</strong></td><td><strong>{hib['hit_rate_at_1']:.4f}</strong></td><td><strong>{hib['hit_rate_at_3']:.4f}</strong></td><td><strong>{hib[f'hit_rate_at_{k}']:.4f}</strong></td><td><strong>{hib[f'precision_at_{k}']:.4f}</strong></td><td><strong>{hib[f'recall_at_{k}']:.4f}</strong></td><td><strong>{hib[f'mrr_at_{k}']:.4f}</strong></td></tr>
            </tbody>
          </table>
        </section>
        """

    propuestas = metrics_payload.get("propuestas_comerciales", [])
    filas_prop = "".join(
        "<tr>"
        f"<td>{p['id']}</td>"
        f"<td>{e(p['tipo'])}</td>"
        f"<td>{e(' + '.join(prod['nombre'] for prod in p['productos']))}</td>"
        f"<td>{p['lift']:.2f}</td>"
        f"<td>Q{p['margen_combo_sugerido']:.2f}</td>"
        f"<td>{e(p['justificacion'])}</td>"
        "</tr>"
        for p in propuestas
    )

    causal = metrics_payload.get("asociacion_no_evidente") or {}
    bloque_causal = ""
    if causal:
        r_c = causal["regla"]
        bloque_causal = f"""
        <section>
          <h2>Análisis Causal de Asociación No Evidente</h2>
          <p><strong>{e(r_c['antecedente'])} → {e(r_c['consecuente'])}</strong>
             (lift={r_c['lift']:.2f}, conf={r_c['confidence']*100:.1f}%, soporte={r_c['support']*100:.2f}%)</p>
          <p>{e(causal.get('conclusion_causal', ''))}</p>
        </section>
        """

    params = metrics_payload["parametros"]
    documento = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <title>Reporte de Reglas de Asociación · Robotín</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem; color: #1f2937; line-height: 1.5; }}
    h1, h2 {{ color: #0f172a; }}
    table {{ border-collapse: collapse; width: 100%; margin: 1rem 0; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 0.5rem 0.75rem; text-align: left; font-size: 0.92rem; }}
    th {{ background: #f1f5f9; }}
    section {{ margin-top: 2rem; }}
  </style>
</head>
<body>
  <h1>Módulo 12 · Reglas de Asociación y Recomendador</h1>
  <p>Fecha de corte: <strong>{e(metrics_payload['fecha_corte'])}</strong> |
     Algoritmo: <strong>{e(metrics_payload['algoritmo'])}</strong> |
     Transacciones: <strong>{metrics_payload['total_transacciones']}</strong> |
     Reglas (lift &gt; 1): <strong>{metrics_payload['total_reglas']}</strong> |
     Parámetros: min_support={params['min_support']}, min_confidence={params['min_confidence']}, min_lift={params['min_lift']}</p>
  <section>
    <h2>Reglas Extraídas</h2>
    <table>
      <thead><tr><th>Antecedente</th><th>Consecuente</th><th>Soporte</th><th>Confianza</th><th>Lift</th></tr></thead>
      <tbody>{filas_reglas}</tbody>
    </table>
  </section>
  {seccion_eval}
  <section>
    <h2>Propuestas Comerciales (Combos / Reacomodo OTC)</h2>
    <table>
      <thead><tr><th>#</th><th>Tipo</th><th>Productos</th><th>Lift</th><th>Margen combo</th><th>Justificación</th></tr></thead>
      <tbody>{filas_prop}</tbody>
    </table>
  </section>
  {bloque_causal}
</body>
</html>
"""
    destino = Path(ruta_salida)
    _escribir_texto_atomico(destino, documento)
    return destino
