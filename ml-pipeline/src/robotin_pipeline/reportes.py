"""Generacion automatizada de reportes HTML consolidados con resultados reales."""

from __future__ import annotations

import html
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from reglas_asociacion.exportador import generar_reporte_html as generar_reporte_reglas_html

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.etapa_abandono import ResultadoEtapaAbandono
from robotin_pipeline.etapa_limpieza import ResultadoEtapaLimpieza
from robotin_pipeline.etapa_pronostico import ResultadoEtapaPronostico
from robotin_pipeline.etapa_reglas import ResultadoEtapaReglas


@dataclass(frozen=True)
class ResultadoReportes:
    """Rutas de los reportes generados por el pipeline."""

    reporte_completo_html: Path
    reporte_reglas_html: Path
    resumen_json: Path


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


def _tabla_html(
    columnas: Sequence[tuple[str, str]],
    filas: Sequence[dict[str, Any]],
    vacio: str = "Sin registros disponibles.",
    max_filas: int | None = None,
) -> str:
    e = html.escape
    datos = list(filas[:max_filas]) if max_filas is not None else list(filas)
    th = "".join(f"<th>{e(titulo)}</th>" for _, titulo in columnas)
    if not datos:
        return f"<table><thead><tr>{th}</tr></thead><tbody><tr><td colspan='{len(columnas)}'>{e(vacio)}</td></tr></tbody></table>"
    cuerpo = []
    for fila in datos:
        celdas = []
        for clave, _ in columnas:
            val = fila.get(clave, "")
            if isinstance(val, bool):
                texto = "Si" if val else "No"
            elif isinstance(val, float):
                texto = f"{val:,.4f}".rstrip("0").rstrip(".") if abs(val) < 10 else f"{val:,.2f}"
            elif val is None:
                texto = "-"
            else:
                texto = str(val)
            celdas.append(f"<td>{e(texto)}</td>")
        cuerpo.append("<tr>" + "".join(celdas) + "</tr>")
    return f"<table><thead><tr>{th}</tr></thead><tbody>{''.join(cuerpo)}</tbody></table>"


def _bloque_grafica(graficas: dict[str, str], clave: str, alt: str) -> str:
    b64 = graficas.get(clave)
    if not b64:
        return ""
    return (
        "<figure class='chart'>"
        f"<img src='data:image/png;base64,{b64}' alt='{html.escape(alt)}' />"
        f"<figcaption>{html.escape(alt)}</figcaption>"
        "</figure>"
    )


def generar_reportes_pipeline(
    config: ConfiguracionPipeline,
    res_limpieza: ResultadoEtapaLimpieza,
    res_pronostico: ResultadoEtapaPronostico,
    res_abandono: ResultadoEtapaAbandono,
    res_reglas: ResultadoEtapaReglas,
    tiempos_etapas: Sequence[dict[str, Any]],
) -> tuple[ResultadoReportes, dict[str, Any]]:
    """Genera el reporte HTML consolidado, el reporte de reglas y el resumen JSON."""
    e = html.escape
    reportes_dir = Path(config.reportes_dir).resolve()
    reportes_dir.mkdir(parents=True, exist_ok=True)

    # 1. Reutilizar el generador HTML nativo del modulo reglas-asociacion
    ruta_reglas_html = generar_reporte_reglas_html(
        reportes_dir / "reporte_reglas.html",
        res_reglas.rules_payload,
        res_reglas.metrics_payload,
    )
    texto_reglas_limpio = "\n".join(
        linea.rstrip() for linea in ruta_reglas_html.read_text(encoding="utf-8").splitlines()
    ) + "\n"
    _escribir_texto_atomico(ruta_reglas_html, texto_reglas_limpio)

    # 2. Seccion limpieza antes y despues
    rep_limp = res_limpieza.reporte_dict
    glob_limp = rep_limp.get("resumen_global", {})
    tablas_limp_filas = []
    for nombre_t, info in rep_limp.get("tablas", {}).items():
        tablas_limp_filas.append(
            {
                "tabla": nombre_t,
                "filas_antes": info.get("filas_antes", 0),
                "filas_despues": info.get("filas_despues", 0),
                "nulos_detectados": info.get("nulos_detectados", 0),
                "nulos_tratados": info.get("nulos_imputados", 0) + info.get("filas_descartadas_por_nulos", 0),
                "duplicados": info.get("duplicados_exactos_eliminados", 0) + info.get("duplicados_logicos_eliminados", 0),
                "fechas_tratadas": info.get("fechas_corregidas", 0) + info.get("fechas_rechazadas", 0),
                "atipicos": info.get("atipicos_acotados", 0) + info.get("atipicos_eliminados", 0),
                "homologados": info.get("nombres_homologados", 0),
            }
        )

    tabla_limp_html = _tabla_html(
        [
            ("tabla", "Tabla"),
            ("filas_antes", "Filas antes"),
            ("filas_despues", "Filas despues"),
            ("nulos_detectados", "Nulos detectados"),
            ("nulos_tratados", "Nulos tratados"),
            ("duplicados", "Duplicados eliminados"),
            ("fechas_tratadas", "Fechas corregidas/rechazadas"),
            ("atipicos", "Atipicos gestionados"),
            ("homologados", "Nombres homologados"),
        ],
        tablas_limp_filas,
    )

    # 3. Quiebres y pronostico
    tabla_q_gripe = _tabla_html(
        [
            ("region", "Region"),
            ("sucursal", "Sucursal"),
            ("inicio", "Inicio"),
            ("fin", "Fin"),
            ("semanas", "Semanas"),
            ("efecto_unidades", "Efecto (uds)"),
            ("efecto_dinero_q", "Efecto (Q)"),
            ("causa", "Causa"),
        ],
        res_pronostico.quiebres_gripe,
        vacio="Sin quiebres por brote IRA en la ventana analizada.",
    )
    tabla_q_desabasto = _tabla_html(
        [
            ("lab_marca", "Laboratorio"),
            ("prod_marca", "Producto marca"),
            ("prod_gen", "Sustituto generico"),
            ("inicio", "Inicio"),
            ("fin", "Fin"),
            ("efecto_marca_uds", "Efecto marca (uds)"),
            ("efecto_gen_uds", "Efecto generico (uds)"),
            ("efecto_neto_q", "Efecto neto (Q)"),
        ],
        res_pronostico.quiebres_desabasto,
        vacio="Sin episodios de desabasto con sustitucion en la ventana.",
    )
    tabla_q_promo = _tabla_html(
        [
            ("promocion", "Promocion"),
            ("objetivo", "Objetivo"),
            ("descuento_pct", "Descuento %"),
            ("inicio", "Inicio"),
            ("fin", "Fin"),
            ("efecto_unidades", "Efecto (uds)"),
            ("efecto_dinero_q", "Efecto (Q)"),
            ("caida_post_promo", "Caida post-promo"),
        ],
        res_pronostico.quiebres_promo,
        vacio="Sin promociones activas en la ventana.",
    )
    tabla_q_sucursal = _tabla_html(
        [
            ("region", "Region"),
            ("sucursal", "Sucursal"),
            ("tipo_evento", "Evento"),
            ("inicio", "Inicio"),
            ("fin", "Fin"),
            ("efecto_unidades", "Efecto sucursal (uds)"),
            ("efecto_vecina_uds", "Efecto vecinas (uds)"),
            ("efecto_dinero_q", "Efecto (Q)"),
        ],
        res_pronostico.quiebres_sucursal,
        vacio="Sin eventos de sucursal con quiebre significativo.",
    )

    tabla_metricas_reg = _tabla_html(
        [
            ("modelo", "Modelo"),
            ("MAE", "MAE"),
            ("RMSE", "RMSE"),
            ("elegido", "Seleccionado"),
        ],
        res_pronostico.tabla_metricas,
    )

    cols_pron = [("sucursal", "Sucursal")]
    if res_pronostico.resumen_pronostico_sucursal:
        for k in res_pronostico.resumen_pronostico_sucursal[0].keys():
            if k != "sucursal":
                cols_pron.append((k, "Total horizonte" if k == "total_horizonte" else k))
    tabla_pron_suc = _tabla_html(cols_pron, res_pronostico.resumen_pronostico_sucursal)

    pedidos_activos = [r for r in res_pronostico.tabla_compras if (r.get("cantidad_a_pedir") or 0) > 0]
    tabla_compras_html = _tabla_html(
        [
            ("sucursal", "Sucursal"),
            ("producto", "Producto"),
            ("tipo_lab", "Tipo"),
            ("demanda_horizonte", "Demanda pronosticada"),
            ("existencias", "Existencias"),
            ("stock_seguridad", "Stock seguridad"),
            ("cantidad_a_pedir", "Cantidad a pedir"),
            ("costo_pedido_q", "Costo pedido (Q)"),
        ],
        pedidos_activos if pedidos_activos else res_pronostico.tabla_compras,
        max_filas=25,
    )

    tabla_decisiones_html = _tabla_html(
        [
            ("decision", "Decision"),
            ("objetivo", "Objetivo"),
            ("accion", "Accion comercial"),
            ("justificacion", "Justificacion con datos"),
        ],
        res_pronostico.decisiones_comerciales,
    )

    # 4. Abandono: comparacion, matrices, umbral, retencion
    m_ab = res_abandono.metrics_payload
    comp_ab_filas = []
    for item in m_ab.get("comparacion_modelos", []):
        cm = item.get("matriz_confusion", [[0, 0], [0, 0]])
        comp_ab_filas.append(
            {
                "nombre": item["nombre"],
                "precision": item["precision"],
                "recall": item["recall"],
                "f1": item["f1"],
                "roc_auc": item["roc_auc"],
                "tn": cm[0][0],
                "fp": cm[0][1],
                "fn": cm[1][0],
                "tp": cm[1][1],
            }
        )
    tabla_ab_comp = _tabla_html(
        [
            ("nombre", "Clasificador"),
            ("precision", "Precision"),
            ("recall", "Recall"),
            ("f1", "F1"),
            ("roc_auc", "ROC-AUC"),
            ("tn", "TN"),
            ("fp", "FP"),
            ("fn", "FN"),
            ("tp", "TP"),
        ],
        comp_ab_filas,
    )

    tabla_umbrales_html = _tabla_html(
        [
            ("umbral", "Umbral"),
            ("precision", "Precision"),
            ("recall", "Recall"),
            ("f1", "F1"),
            ("clientes_contactados", "Contactados"),
            ("falsos_negativos", "Falsos negativos"),
            ("costo_total", "Costo total (Q)"),
        ],
        m_ab.get("tabla_umbrales", []),
    )

    tabla_riesgo_html = _tabla_html(
        [
            ("cliente_id", "Cliente ID"),
            ("probabilidad_abandono", "Prob. abandono"),
            ("recencia_dias", "Recencia (dias)"),
            ("frecuencia_compras", "Compras"),
            ("monto_total", "Monto total (Q)"),
            ("segmento_valor", "Segmento"),
            ("campana_propuesta", "Propuesta de retencion"),
        ],
        res_abandono.clientes_en_riesgo,
        vacio="Ningun cliente supero el umbral de riesgo configurado.",
        max_filas=30,
    )

    # 5. Reglas de asociacion, evaluacion y propuestas comerciales
    reglas_filas = [
        {
            "antecedente": " + ".join(a["nombre"] for a in r["antecedents"]),
            "consecuente": " + ".join(c["nombre"] for c in r["consequents"]),
            "support": r["support"],
            "confidence": r["confidence"],
            "lift": r["lift"],
        }
        for r in res_reglas.rules_payload.get("reglas", [])
    ]
    tabla_reglas_html = _tabla_html(
        [
            ("antecedente", "Antecedente"),
            ("consecuente", "Consecuente"),
            ("support", "Soporte"),
            ("confidence", "Confianza"),
            ("lift", "Lift"),
        ],
        reglas_filas,
        vacio="Sin reglas que superen los umbrales de soporte, confianza y lift.",
        max_filas=40,
    )

    m_reg = res_reglas.metrics_payload
    ev_reg = m_reg.get("evaluacion_temporal", {})
    eval_reg_html = "<p>Evaluacion temporal no disponible para la ventana actual.</p>"
    if ev_reg.get("evaluado"):
        k = ev_reg["k"]
        filas_ev = []
        for clave_est, etiqueta in (
            ("linea_base_mas_vendidos", "Linea base (mas vendidos)"),
            ("reglas_puras", "Reglas puras"),
            ("recomendador_hibrido", "Recomendador hibrido"),
        ):
            bloque = ev_reg[clave_est]
            filas_ev.append(
                {
                    "estrategia": etiqueta,
                    "hit_1": bloque["hit_rate_at_1"],
                    "hit_3": bloque["hit_rate_at_3"],
                    "hit_k": bloque[f"hit_rate_at_{k}"],
                    "prec_k": bloque[f"precision_at_{k}"],
                    "rec_k": bloque[f"recall_at_{k}"],
                    "mrr_k": bloque[f"mrr_at_{k}"],
                }
            )
        seg = ev_reg.get("validacion_seguridad_cliente", {})
        eval_reg_html = (
            f"<p>Ventana temporal: <strong>{e(ev_reg['fecha_corte_train'])}</strong> -> "
            f"<strong>{e(ev_reg['fecha_fin_test'])}</strong> | Canastas multilinea en test: "
            f"<strong>{ev_reg['canastas_test_multilinea']}</strong> | "
            f"Receta recomendada a cliente: <strong>{seg.get('productos_receta_recomendados', 0)}</strong> | "
            f"Sin stock recomendado: <strong>{seg.get('productos_sin_stock_recomendados', 0)}</strong></p>"
            + _tabla_html(
                [
                    ("estrategia", "Estrategia"),
                    ("hit_1", "Hit@1"),
                    ("hit_3", "Hit@3"),
                    ("hit_k", f"Hit@{k}"),
                    ("prec_k", f"Precision@{k}"),
                    ("rec_k", f"Recall@{k}"),
                    ("mrr_k", f"MRR@{k}"),
                ],
                filas_ev,
            )
        )

    prop_filas = [
        {
            "id": p.get("id"),
            "tipo": p.get("tipo"),
            "productos": " + ".join(prod["nombre"] for prod in p.get("productos", [])),
            "lift": p.get("lift"),
            "margen": p.get("margen_combo_sugerido"),
            "justificacion": p.get("justificacion"),
        }
        for p in m_reg.get("propuestas_comerciales", [])
    ]
    tabla_prop_reg = _tabla_html(
        [
            ("id", "#"),
            ("tipo", "Tipo"),
            ("productos", "Productos"),
            ("lift", "Lift"),
            ("margen", "Margen combo (Q)"),
            ("justificacion", "Justificacion"),
        ],
        prop_filas,
        vacio="Sin propuestas comerciales generadas.",
    )

    causal = m_reg.get("asociacion_no_evidente") or {}
    bloque_causal_html = ""
    if causal and causal.get("regla"):
        rc = causal["regla"]
        bloque_causal_html = (
            "<h3>6.4 Analisis causal de asociacion no evidente</h3>"
            f"<p><strong>{e(rc.get('antecedente', ''))} -&gt; {e(rc.get('consecuente', ''))}</strong> "
            f"(lift={rc.get('lift', 0):.2f}, confianza={rc.get('confidence', 0)*100:.1f}%, "
            f"soporte={rc.get('support', 0)*100:.2f}%)</p>"
            f"<p>{e(str(causal.get('conclusion_causal', '')))}</p>"
        )

    tabla_tiempos = _tabla_html(
        [
            ("nombre", "Etapa"),
            ("estado", "Estado"),
            ("duracion_segundos", "Duracion (seg)"),
        ],
        list(tiempos_etapas),
    )

    cm_final = m_ab["matriz_confusion"]
    met_ab = m_ab["metricas"]

    documento_html = f"""<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <title>Reporte Consolidado del Pipeline Analitico - Robotin</title>
  <style>
    body {{ font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; margin: 2rem auto; max-width: 1220px; color: #0f172a; line-height: 1.5; padding: 0 1rem; }}
    h1 {{ border-bottom: 2px solid #0284c7; padding-bottom: 0.5rem; }}
    h2 {{ margin-top: 2.2rem; color: #0369a1; border-bottom: 1px solid #cbd5e1; padding-bottom: 0.3rem; }}
    h3 {{ margin-top: 1.4rem; color: #1e293b; }}
    .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 0.9rem; margin: 1rem 0; }}
    .kpi {{ background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 8px; padding: 0.8rem 1rem; }}
    .kpi strong {{ display: block; font-size: 1.25rem; color: #0f172a; }}
    .kpi span {{ font-size: 0.85rem; color: #475569; }}
    table {{ border-collapse: collapse; width: 100%; margin: 0.9rem 0; font-size: 0.88rem; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 0.45rem 0.65rem; text-align: left; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    tr:nth-child(even) td {{ background: #f8fafc; }}
    .chart {{ margin: 1.1rem 0; text-align: center; }}
    .chart img {{ max-width: 100%; height: auto; border: 1px solid #e2e8f0; border-radius: 6px; }}
    .chart figcaption {{ font-size: 0.84rem; color: #475569; margin-top: 0.35rem; }}
  </style>
</head>
<body>
  <h1>Reporte Consolidado de Analitica y Modelos - Robotin</h1>
  <div class="kpi-grid">
    <div class="kpi"><span>Fuente de datos</span><strong>{e(res_limpieza.origen_descripcion)}</strong></div>
    <div class="kpi"><span>Ventana analizada</span><strong>{e(res_pronostico.fecha_inicio_efectiva.isoformat())} a {e(res_pronostico.fecha_corte_efectiva.isoformat())}</strong></div>
    <div class="kpi"><span>Modelo pronostico</span><strong>{e(res_pronostico.nombre_modelo_activo)}</strong></div>
    <div class="kpi"><span>Clasificador abandono</span><strong>{e(m_ab['clasificador'])} (u={m_ab['umbral']:.2f})</strong></div>
    <div class="kpi"><span>Reglas de asociacion</span><strong>{m_reg['total_reglas']} ({e(res_reglas.algoritmo)})</strong></div>
    <div class="kpi"><span>Inversion sugerida compras</span><strong>Q{res_pronostico.inversion_total_compras_q:,.2f}</strong></div>
  </div>

  <section id="limpieza">
    <h2>1. Calidad de Datos: Comparacion Antes y Despues de la Limpieza</h2>
    <p>Filas totales antes: <strong>{glob_limp.get('filas_antes', 0):,}</strong> |
       Filas totales despues: <strong>{glob_limp.get('filas_despues', 0):,}</strong> |
       Duplicados eliminados: <strong>{glob_limp.get('duplicados_exactos_eliminados', 0) + glob_limp.get('duplicados_logicos_eliminados', 0):,}</strong> |
       Nombres homologados: <strong>{glob_limp.get('nombres_homologados', 0):,}</strong></p>
    {tabla_limp_html}
  </section>

  <section id="quiebres">
    <h2>2. Analisis y Graficas de Quiebres de Ventas</h2>
    <h3>2.1 Brote de gripe regional (IRA)</h3>
    {tabla_q_gripe}
    {_bloque_grafica(res_pronostico.graficas_base64, 'quiebre_gripe', 'Ventas semanales de antigripales y analgesicos vs casos de IRA por region')}
    <h3>2.2 Desabasto de laboratorio y sustitucion por generico</h3>
    {tabla_q_desabasto}
    {_bloque_grafica(res_pronostico.graficas_base64, 'quiebre_desabasto', 'Desabasto de marca y sustitucion hacia generico del mismo principio activo')}
    <h3>2.3 Promociones y efecto post-promocion</h3>
    {tabla_q_promo}
    {_bloque_grafica(res_pronostico.graficas_base64, 'quiebre_promociones', 'Impacto semanal de promociones y comportamiento posterior')}
    <h3>2.4 Eventos de sucursal y traslado a sucursales vecinas</h3>
    {tabla_q_sucursal}
    {_bloque_grafica(res_pronostico.graficas_base64, 'quiebre_sucursal', 'Eventos de sucursal y traslado de demanda a sucursales vecinas')}
  </section>

  <section id="pronostico">
    <h2>3. Comparacion de Modelos de Regresion (MAE y RMSE)</h2>
    <p>Entrenamiento hasta <strong>{e(res_pronostico.semana_fin_train.isoformat())}</strong> |
       Prueba temporal: <strong>{e(res_pronostico.semanas_test[0].isoformat())}</strong> a
       <strong>{e(res_pronostico.semanas_test[-1].isoformat())}</strong>.</p>
    <p><strong>Modelo activo:</strong> {e(res_pronostico.nombre_modelo_activo)} &mdash; {e(res_pronostico.defensa_modelo)}</p>
    {tabla_metricas_reg}
    {_bloque_grafica(res_pronostico.graficas_base64, 'comparacion_regresion', 'Comparacion de MAE y RMSE e importancia de variables en regresion')}
  </section>

  <section id="decisiones-pronostico">
    <h2>4. Pronosticos y Decisiones de Compra, Precio y Promocion</h2>
    <h3>4.1 Demanda pronosticada por sucursal ({config.horizonte_semanas} semanas)</h3>
    {tabla_pron_suc}
    {_bloque_grafica(res_pronostico.graficas_base64, 'pronostico_demanda', 'Historico reciente y demanda pronosticada por sucursal')}
    <h3>4.2 Ordenes de compra sugeridas (inversion total Q{res_pronostico.inversion_total_compras_q:,.2f})</h3>
    {tabla_compras_html}
    <h3>4.3 Decisiones de precio y promocion respaldadas con datos</h3>
    {tabla_decisiones_html}
  </section>

  <section id="abandono">
    <h2>5. Clasificacion de Abandono de Clientes ({config.horizonte_abandono_dias} dias)</h2>
    <p>Cortes de entrenamiento: <strong>{e(', '.join(m_ab['fechas_corte_train']))}</strong> |
       Corte de prueba temporal: <strong>{e(m_ab['fecha_corte_test'])}</strong> |
       Registros train/test: <strong>{m_ab['tamanos']['train']}/{m_ab['tamanos']['test']}</strong></p>
    <p>Metricas del modelo exportado (<strong>{e(m_ab['clasificador'])}</strong>, umbral=<strong>{m_ab['umbral']:.2f}</strong>):
       Precision=<strong>{met_ab['precision']:.4f}</strong> | Recall=<strong>{met_ab['recall']:.4f}</strong> |
       F1=<strong>{met_ab['f1']:.4f}</strong> | ROC-AUC=<strong>{met_ab['roc_auc']:.4f}</strong> |
       PR-AUC=<strong>{met_ab['pr_auc']:.4f}</strong> |
       Matriz de confusion: TN={cm_final['tn']}, FP={cm_final['fp']}, FN={cm_final['fn']}, TP={cm_final['tp']}</p>
    <h3>5.1 Comparacion de clasificadores y matrices de confusion</h3>
    {tabla_ab_comp}
    {_bloque_grafica(res_abandono.graficas_base64, 'abandono_comparacion', 'Comparacion de Precision, Recall, F1 y ROC-AUC en clasificacion de abandono')}
    {_bloque_grafica(res_abandono.graficas_base64, 'abandono_matrices_confusion', 'Matrices de confusion por clasificador')}
    <h3>5.2 Evaluacion del umbral de decision</h3>
    <p>Umbral optimo economico: <strong>{res_abandono.umbral_optimo_economico:.2f}</strong> |
       Umbral aplicado: <strong>{res_abandono.umbral_elegido:.2f}</strong>
       (costo retencion Q{config.costo_retencion:.2f}, margen perdido Q{config.margen_perdido:.2f}).</p>
    {_bloque_grafica(res_abandono.graficas_base64, 'abandono_umbral', 'Curva de costo economico, F1 y Recall por umbral de decision')}
    {tabla_umbrales_html}
    <h3>5.3 Clientes en riesgo y propuestas de retencion ({len(res_abandono.clientes_en_riesgo)} clientes)</h3>
    {tabla_riesgo_html}
  </section>

  <section id="reglas">
    <h2>6. Reglas de Asociacion y Evaluacion de Recomendaciones</h2>
    <p>Algoritmo: <strong>{e(res_reglas.algoritmo)}</strong> | Transacciones: <strong>{m_reg['total_transacciones']:,}</strong> |
       Reglas validas (lift &gt; 1): <strong>{m_reg['total_reglas']}</strong> |
       min_support={config.min_support}, min_confidence={config.min_confidence}, min_lift={config.min_lift}</p>
    <h3>6.1 Reglas con soporte, confianza y lift</h3>
    {tabla_reglas_html}
    <h3>6.2 Evaluacion de recomendaciones contra linea base</h3>
    {eval_reg_html}
    <h3>6.3 Decisiones comerciales (combos y reacomodo OTC)</h3>
    {tabla_prop_reg}
    {bloque_causal_html}
  </section>

  <section id="rendimiento">
    <h2>7. Rendimiento del Pipeline por Etapa</h2>
    {tabla_tiempos}
  </section>
</body>
</html>
"""

    ruta_completo = reportes_dir / "reporte_pipeline_completo.html"
    _escribir_texto_atomico(ruta_completo, documento_html)

    resumen_json_data = {
        "configuracion": config.resumen_seguro(),
        "limpieza": glob_limp,
        "pronostico": {
            "modelo_activo": res_pronostico.modelo_activo,
            "tabla_metricas": res_pronostico.tabla_metricas,
            "inversion_total_compras_q": res_pronostico.inversion_total_compras_q,
            "decisiones_comerciales": res_pronostico.decisiones_comerciales,
        },
        "abandono": {
            "clasificador": m_ab["clasificador"],
            "umbral": m_ab["umbral"],
            "metricas": m_ab["metricas"],
            "matriz_confusion": m_ab["matriz_confusion"],
            "total_clientes_en_riesgo": len(res_abandono.clientes_en_riesgo),
        },
        "reglas": {
            "algoritmo": res_reglas.algoritmo,
            "total_transacciones": m_reg["total_transacciones"],
            "total_reglas": m_reg["total_reglas"],
            "evaluacion_temporal": ev_reg,
        },
        "tiempos_etapas": list(tiempos_etapas),
    }
    ruta_resumen_json = reportes_dir / "resumen_ejecucion.json"
    _escribir_texto_atomico(
        ruta_resumen_json, json.dumps(resumen_json_data, indent=2, ensure_ascii=False) + "\n"
    )

    salida = ResultadoReportes(
        reporte_completo_html=ruta_completo,
        reporte_reglas_html=ruta_reglas_html,
        resumen_json=ruta_resumen_json,
    )
    detalle = {
        "reporte_completo_html": str(ruta_completo),
        "reporte_reglas_html": str(ruta_reglas_html),
        "resumen_json": str(ruta_resumen_json),
    }
    return salida, detalle
