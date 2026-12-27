"""Etapa de clasificacion de abandono reutilizando clasificacion-abandono y contrato ONNX."""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Mapping, Sequence

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from clasificacion_abandono.entrenamiento import (
    calcular_importancia_variables,
    construir_modelos,
    evaluar_predicciones,
    tabla_umbral_economico,
)
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import FloatTensorType
from sklearn.metrics import average_precision_score, confusion_matrix
from sklearn.pipeline import Pipeline

from robotin_pipeline.config import ConfiguracionPipeline

CHURN_FEATURE_CATALOG: tuple[str, ...] = (
    "recencia_dias",
    "frecuencia_compras",
    "monto_total",
    "ticket_promedio",
    "dias_entre_compras_promedio",
    "tendencia_gasto_30d",
    "uso_promociones_pct",
    "diversidad_categorias",
    "antiguedad_dias",
    "afiliado_lealtad",
)

NOMBRES_CLASIFICADOR_EXPORT: dict[str, str] = {
    "regresion_logistica": "LogisticRegression",
    "arbol_decision": "DecisionTreeClassifier",
    "bosque_aleatorio": "RandomForestClassifier",
}


@dataclass(frozen=True)
class ResultadoEtapaAbandono:
    """Salida completa de la etapa de clasificacion de abandono."""

    fecha_corte_efectiva: date
    fecha_corte_test: date
    fechas_corte_train: tuple[date, ...]
    clasificador_elegido: str
    umbral_elegido: float
    umbral_optimo_economico: float
    onnx_bytes: bytes
    metrics_payload: dict[str, Any]
    clientes_en_riesgo: list[dict[str, Any]]
    graficas_base64: dict[str, str] = field(default_factory=dict)


def _figura_a_base64(fig: plt.Figure) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=115, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _construir_dataset_corte_compatible(
    clientes: pd.DataFrame,
    ventas: pd.DataFrame,
    fecha_corte: date | str | pd.Timestamp,
    horizonte_dias: int = 60,
    detalle_venta: pd.DataFrame | None = None,
    productos: pd.DataFrame | None = None,
    incluir_etiqueta: bool = True,
) -> pd.DataFrame:
    """Construye variables exactamente alineadas con marketing-mcp sin fuga de futuro.

    La ventana historica incluye hasta fecha_corte (<= corte, identico a queries.ts de marketing-mcp)
    y la etiqueta de abandono observa estrictamente el futuro (corte, corte + horizonte_dias].
    """
    corte = pd.Timestamp(fecha_corte).normalize()
    inicio_30d = corte - pd.Timedelta(days=30)
    fin_horizonte = corte + pd.Timedelta(days=horizonte_dias)

    cli = clientes.copy()
    cli["fecha_registro"] = pd.to_datetime(cli["fecha_registro"]).dt.normalize()
    cli = cli[cli["fecha_registro"] <= corte].copy()

    ven = ventas.copy()
    ven["fecha"] = pd.to_datetime(ven["fecha"])
    ven["fecha_dia"] = ven["fecha"].dt.normalize()
    ven["total"] = pd.to_numeric(ven["total"], errors="coerce").fillna(0.0).astype(float)
    ven = ven[ven["cliente_id"].notna()].copy()
    ven["cliente_id"] = pd.to_numeric(ven["cliente_id"], errors="coerce").dropna().astype(int)

    ven_pasado = ven[ven["fecha_dia"] <= corte].copy()
    if ven_pasado.empty or cli.empty:
        cols = ["cliente_id", "fecha_corte", *CHURN_FEATURE_CATALOG]
        if incluir_etiqueta:
            cols.append("abandono")
        return pd.DataFrame(columns=cols)

    agg_base = (
        ven_pasado.groupby("cliente_id")
        .agg(
            ultima_compra=("fecha_dia", "max"),
            primera_compra=("fecha_dia", "min"),
            frecuencia_compras=("venta_id", "nunique"),
            monto_total=("total", "sum"),
        )
        .reset_index()
    )

    gasto_30d = (
        ven_pasado[ven_pasado["fecha_dia"] > inicio_30d]
        .groupby("cliente_id")["total"]
        .sum()
        .rename("gasto_30d")
    )

    df = cli[["cliente_id", "afiliado_lealtad", "fecha_registro"]].merge(
        agg_base, on="cliente_id", how="inner"
    )

    df = df.merge(gasto_30d, on="cliente_id", how="left")
    df["gasto_30d"] = df["gasto_30d"].fillna(0.0).astype(float)

    df["antiguedad_dias"] = np.maximum(0.0, (corte - df["fecha_registro"]).dt.days.astype(float))
    df["recencia_dias"] = np.maximum(0.0, (corte - df["ultima_compra"]).dt.days.astype(float))
    df["frecuencia_compras"] = df["frecuencia_compras"].astype(float)
    df["monto_total"] = df["monto_total"].astype(float)
    df["ticket_promedio"] = np.where(
        df["frecuencia_compras"] > 0,
        df["monto_total"] / df["frecuencia_compras"],
        0.0,
    )

    lapso_compras = np.maximum(0.0, (df["ultima_compra"] - df["primera_compra"]).dt.days.astype(float))
    df["dias_entre_compras_promedio"] = np.where(
        df["frecuencia_compras"] > 1,
        lapso_compras / (df["frecuencia_compras"] - 1.0),
        np.where(df["frecuencia_compras"] == 1, df["antiguedad_dias"], 0.0),
    )

    meses_activos = np.maximum(1.0, df["antiguedad_dias"] / 30.0)
    gasto_mensual_prom = df["monto_total"] / meses_activos
    df["tendencia_gasto_30d"] = np.where(
        gasto_mensual_prom > 0,
        df["gasto_30d"] / gasto_mensual_prom,
        0.0,
    )
    df["afiliado_lealtad"] = df["afiliado_lealtad"].astype(bool).astype(float)

    if detalle_venta is not None and not detalle_venta.empty:
        det = detalle_venta.merge(ven_pasado[["venta_id", "cliente_id"]], on="venta_id", how="inner")
        if not det.empty:
            promo = (
                det.assign(con_desc=(pd.to_numeric(det["descuento"], errors="coerce").fillna(0.0) > 0).astype(float))
                .groupby("cliente_id")["con_desc"]
                .mean()
                .rename("uso_promociones_pct")
            )
            df = df.merge(promo, on="cliente_id", how="left")
            df["uso_promociones_pct"] = df["uso_promociones_pct"].fillna(0.0)

            if productos is not None and not productos.empty:
                det_prod = det.merge(productos[["producto_id", "categoria"]], on="producto_id", how="left")
                cats = (
                    det_prod.assign(cat=det_prod["categoria"].fillna("Sin categoria"))
                    .groupby("cliente_id")["cat"]
                    .nunique()
                    .rename("diversidad_categorias")
                )
                df = df.merge(cats, on="cliente_id", how="left")
                df["diversidad_categorias"] = df["diversidad_categorias"].fillna(0.0).astype(float)
            else:
                df["diversidad_categorias"] = 0.0
        else:
            df["uso_promociones_pct"] = 0.0
            df["diversidad_categorias"] = 0.0
    else:
        df["uso_promociones_pct"] = 0.0
        df["diversidad_categorias"] = 0.0

    df["fecha_corte"] = corte.strftime("%Y-%m-%d")

    if incluir_etiqueta:
        ven_futuro = ven[(ven["fecha_dia"] > corte) & (ven["fecha_dia"] <= fin_horizonte)]
        activos_futuro = set(ven_futuro["cliente_id"].unique())
        df["abandono"] = (~df["cliente_id"].isin(activos_futuro)).astype(int)

    cols = ["cliente_id", "fecha_corte", *CHURN_FEATURE_CATALOG]
    if incluir_etiqueta:
        cols.append("abandono")
    return df[cols].reset_index(drop=True)


def _derivar_cortes_temporales(
    ventas: pd.DataFrame,
    config: ConfiguracionPipeline,
) -> tuple[date, tuple[date, ...], date]:
    fechas = pd.to_datetime(ventas["fecha"]).dropna()
    if fechas.empty:
        raise ValueError("No existen ventas validas para clasificacion de abandono.")

    min_fecha = fechas.min().normalize()
    max_fecha = fechas.max().normalize()
    corte_efectivo = min(pd.Timestamp(config.fecha_corte), max_fecha) if config.fecha_corte else max_fecha
    horizonte = pd.Timedelta(days=config.horizonte_abandono_dias)

    if config.fecha_corte_test_abandono is not None:
        corte_test = pd.Timestamp(config.fecha_corte_test_abandono).normalize()
        if corte_test + horizonte > corte_efectivo + pd.Timedelta(days=1):
            raise ValueError(
                f"fecha_corte_test_abandono ({corte_test.date()}) + horizonte ({config.horizonte_abandono_dias}d) "
                f"excede la fecha de corte efectiva ({corte_efectivo.date()})."
            )
    else:
        corte_test = corte_efectivo - horizonte

    if config.fechas_corte_train_abandono:
        cortes_train = tuple(sorted(config.fechas_corte_train_abandono))
    else:
        # Cortes historicos estrictamente sin traslape con la ventana de prueba: t_train + horizonte <= corte_test
        ancla_train = corte_test - horizonte
        candidatos = [ancla_train - pd.Timedelta(days=30 * paso) for paso in (2, 1, 0)]
        min_historia = min_fecha + pd.Timedelta(days=45)
        validos = [c.date() for c in candidatos if c >= min_historia and c < corte_test]
        if not validos:
            # Respaldo seguro para ventanas muy cortas
            alt = max(min_fecha + pd.Timedelta(days=30), corte_test - horizonte)
            if alt >= corte_test:
                raise ValueError(
                    "Historial insuficiente para separar entrenamiento y prueba temporal en clasificacion de abandono."
                )
            validos = [alt.date()]
        cortes_train = tuple(validos)

    return corte_efectivo.date(), cortes_train, corte_test.date()


def _aplicar_semilla_modelos(modelos: dict[str, Any], semilla: int) -> dict[str, Any]:
    for modelo in modelos.values():
        if isinstance(modelo, Pipeline):
            if hasattr(modelo.steps[-1][1], "random_state"):
                modelo.set_params(**{f"{modelo.steps[-1][0]}__random_state": semilla})
        elif hasattr(modelo, "random_state"):
            modelo.set_params(random_state=semilla)
    return modelos


def _exportar_onnx_bytes(modelo: Any, n_features: int) -> bytes:
    tipo_inicial = [("float_input", FloatTensorType([None, n_features]))]
    if isinstance(modelo, Pipeline):
        opciones = {id(modelo.steps[-1][1]): {"zipmap": False}}
    else:
        opciones = {id(modelo): {"zipmap": False}}
    onnx_model = convert_sklearn(modelo, initial_types=tipo_inicial, options=opciones)
    return onnx_model.SerializeToString()


def _generar_propuestas_retencion_compat(
    df_clientes: pd.DataFrame,
    y_prob: np.ndarray,
    umbral: float,
) -> list[dict[str, Any]]:
    df = df_clientes.copy()
    df["probabilidad_abandono"] = np.round(y_prob, 4)
    en_riesgo = df[df["probabilidad_abandono"] >= umbral].copy()
    if en_riesgo.empty:
        return []

    mediana_monto = float(en_riesgo["monto_total"].median())
    en_riesgo["segmento_valor"] = np.where(
        en_riesgo["monto_total"] >= mediana_monto,
        "Alto valor",
        "Valor estandar",
    )
    en_riesgo["campana_propuesta"] = np.where(
        en_riesgo["segmento_valor"] == "Alto valor",
        "Cupon 15% + contacto personalizado de fidelizacion",
        "Recordatorio automatico + descuento 10% en proxima compra",
    )

    cols = [
        "cliente_id",
        "probabilidad_abandono",
        "recencia_dias",
        "frecuencia_compras",
        "monto_total",
        "afiliado_lealtad",
        "segmento_valor",
        "campana_propuesta",
    ]
    registros = en_riesgo[cols].sort_values("probabilidad_abandono", ascending=False).to_dict(orient="records")
    for reg in registros:
        reg["cliente_id"] = int(reg["cliente_id"])
        reg["probabilidad_abandono"] = float(reg["probabilidad_abandono"])
        reg["recencia_dias"] = round(float(reg["recencia_dias"]), 2)
        reg["frecuencia_compras"] = int(reg["frecuencia_compras"])
        reg["monto_total"] = round(float(reg["monto_total"]), 2)
        reg["afiliado_lealtad"] = bool(reg["afiliado_lealtad"])
    return registros


def _graficar_resultados_abandono(
    comparacion: Sequence[dict[str, Any]],
    tabla_umbrales: Sequence[dict[str, Any]],
    umbral_elegido: float,
) -> dict[str, str]:
    graficas: dict[str, str] = {}

    # 1. Comparacion de clasificadores
    nombres = [r["nombre"] for r in comparacion]
    x = np.arange(len(nombres))
    ancho = 0.2
    fig, ax = plt.subplots(figsize=(11, 4.0))
    for offset, metrica, color in (
        (-1.5 * ancho, "precision", "#1f77b4"),
        (-0.5 * ancho, "recall", "#ff7f0e"),
        (0.5 * ancho, "f1", "#2ca02c"),
        (1.5 * ancho, "roc_auc", "#9467bd"),
    ):
        vals = [r[metrica] for r in comparacion]
        ax.bar(x + offset, vals, width=ancho, label=metrica.upper(), color=color, alpha=0.88)
    ax.set_xticks(x)
    ax.set_xticklabels(nombres)
    ax.set_ylim(0, 1.05)
    ax.set_ylabel("Puntaje")
    ax.set_title("Comparacion de clasificadores de abandono en validacion temporal", fontweight="bold")
    ax.legend(ncol=4, fontsize=8)
    ax.grid(True, axis="y", alpha=0.25)
    fig.tight_layout()
    graficas["abandono_comparacion"] = _figura_a_base64(fig)

    # 2. Matrices de confusion
    n_mod = len(comparacion)
    fig, axes = plt.subplots(1, n_mod, figsize=(3.4 * n_mod, 3.2))
    if n_mod == 1:
        axes = [axes]
    for ax, r in zip(axes, comparacion):
        cm = np.array(r["matriz_confusion"], dtype=int)
        ax.imshow(cm, cmap="Blues")
        ax.set_title(r["nombre"], fontsize=9, fontweight="bold")
        ax.set_xticks([0, 1])
        ax.set_yticks([0, 1])
        ax.set_xticklabels(["Pred 0", "Pred 1"], fontsize=8)
        ax.set_yticklabels(["Real 0", "Real 1"], fontsize=8)
        for i in range(2):
            for j in range(2):
                ax.text(j, i, str(cm[i, j]), ha="center", va="center", color="#0f172a", fontweight="bold")
    fig.suptitle("Matrices de confusion por modelo (clase 1 = abandono)", fontweight="bold")
    fig.tight_layout()
    graficas["abandono_matrices_confusion"] = _figura_a_base64(fig)

    # 3. Evaluacion economica de umbral
    if tabla_umbrales:
        u = [row["umbral"] for row in tabla_umbrales]
        costos = [row["costo_total"] for row in tabla_umbrales]
        f1s = [row["f1"] for row in tabla_umbrales]
        recalls = [row["recall"] for row in tabla_umbrales]
        fig, ax1 = plt.subplots(figsize=(10.5, 3.8))
        ax1.plot(u, costos, marker="o", color="#d62728", label="Costo total (Q)")
        ax1.axvline(umbral_elegido, ls="--", color="#0f172a", label=f"Umbral elegido ({umbral_elegido:.2f})")
        ax1.set_xlabel("Umbral de decision")
        ax1.set_ylabel("Costo total (Q)", color="#d62728")
        ax1.grid(True, alpha=0.25)

        ax2 = ax1.twinx()
        ax2.plot(u, f1s, marker="s", ms=3.5, ls="--", color="#2ca02c", label="F1")
        ax2.plot(u, recalls, marker="^", ms=3.5, ls=":", color="#1f77b4", label="Recall")
        ax2.set_ylabel("F1 / Recall", color="#1f77b4")
        ax2.set_ylim(0, 1.05)

        h1, l1 = ax1.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax1.legend(h1 + h2, l1 + l2, loc="upper right", fontsize=8)
        ax1.set_title("Evaluacion de umbral de decision y costo economico esperado", fontweight="bold")
        fig.tight_layout()
        graficas["abandono_umbral"] = _figura_a_base64(fig)

    return graficas


def ejecutar_etapa_abandono(
    tablas_limpias: Mapping[str, pd.DataFrame],
    config: ConfiguracionPipeline,
) -> tuple[ResultadoEtapaAbandono, dict[str, Any]]:
    """Entrena y evalua clasificadores de abandono sin fuga temporal y prepara artefactos ONNX."""
    clientes = tablas_limpias["cliente"]
    ventas = tablas_limpias["venta"]
    detalle_venta = tablas_limpias["detalle_venta"]
    productos = tablas_limpias["producto"]

    corte_efectivo, cortes_train, corte_test = _derivar_cortes_temporales(ventas, config)

    # Filtrar ventas estrictamente <= fecha_corte_efectiva para evitar fuga de futuro
    ventas_corte = ventas.copy()
    ventas_corte["fecha"] = pd.to_datetime(ventas_corte["fecha"])
    ventas_corte = ventas_corte[ventas_corte["fecha"] <= pd.Timestamp(corte_efectivo) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)]

    partes_train = [
        _construir_dataset_corte_compatible(
            clientes=clientes,
            ventas=ventas_corte,
            fecha_corte=fc,
            horizonte_dias=config.horizonte_abandono_dias,
            detalle_venta=detalle_venta,
            productos=productos,
            incluir_etiqueta=True,
        )
        for fc in cortes_train
    ]
    df_train = pd.concat([p for p in partes_train if not p.empty], ignore_index=True) if partes_train else pd.DataFrame()
    df_test = _construir_dataset_corte_compatible(
        clientes=clientes,
        ventas=ventas_corte,
        fecha_corte=corte_test,
        horizonte_dias=config.horizonte_abandono_dias,
        detalle_venta=detalle_venta,
        productos=productos,
        incluir_etiqueta=True,
    )

    if df_train.empty or df_test.empty:
        raise ValueError(
            f"No hay suficientes registros para entrenar/evaluar abandono (train={len(df_train)}, test={len(df_test)})."
        )

    x_train = df_train[list(CHURN_FEATURE_CATALOG)].astype(np.float32)
    y_train = df_train["abandono"].to_numpy(dtype=int)
    x_test = df_test[list(CHURN_FEATURE_CATALOG)].astype(np.float32)
    y_test = df_test["abandono"].to_numpy(dtype=int)

    if len(np.unique(y_train)) < 2:
        raise ValueError("El conjunto de entrenamiento de abandono solo contiene una clase.")

    comparacion = []

    # Linea base heuristica de Module 11: recencia > 45 dias
    y_pred_base = (df_test["recencia_dias"].to_numpy() > 45.0).astype(int)
    y_prob_base = np.clip(df_test["recencia_dias"].to_numpy() / 90.0, 0.0, 1.0)
    comparacion.append(evaluar_predicciones("linea_base_45d", y_test, y_pred_base, y_prob_base))

    modelos = _aplicar_semilla_modelos(construir_modelos(), config.semilla)
    if config.clasificador_abandono not in modelos:
        raise ValueError(f"Clasificador no soportado: {config.clasificador_abandono}")

    modelos_entrenados: dict[str, Any] = {}
    probs_test: dict[str, np.ndarray] = {}

    for nombre, modelo in modelos.items():
        modelo.fit(x_train, y_train)
        prob = modelo.predict_proba(x_test)[:, 1]
        pred = (prob >= 0.5).astype(int)
        comparacion.append(evaluar_predicciones(nombre, y_test, pred, prob))
        modelos_entrenados[nombre] = modelo
        probs_test[nombre] = prob

    modelo_final = modelos_entrenados[config.clasificador_abandono]
    prob_final = probs_test[config.clasificador_abandono]

    # Seleccion del umbral economico en validacion temporal interna (sin fuga hacia df_test)
    if len(cortes_train) >= 2:
        corte_val_umbral = cortes_train[-1].isoformat()
        df_tr_u = df_train[df_train["fecha_corte"] < corte_val_umbral]
        df_va_u = df_train[df_train["fecha_corte"] == corte_val_umbral]
        if not df_tr_u.empty and not df_va_u.empty and len(np.unique(df_tr_u["abandono"])) >= 2:
            modelo_u = _aplicar_semilla_modelos(construir_modelos(), config.semilla)[config.clasificador_abandono]
            modelo_u.fit(
                df_tr_u[list(CHURN_FEATURE_CATALOG)].astype(np.float32),
                df_tr_u["abandono"].to_numpy(dtype=int),
            )
            prob_va_u = modelo_u.predict_proba(
                df_va_u[list(CHURN_FEATURE_CATALOG)].astype(np.float32)
            )[:, 1]
            tabla_umbrales, umbral_optimo = tabla_umbral_economico(
                df_va_u["abandono"].to_numpy(dtype=int),
                prob_va_u,
                costo_retencion=config.costo_retencion,
                margen_perdido=config.margen_perdido,
            )
        else:
            tabla_umbrales, umbral_optimo = tabla_umbral_economico(
                y_train,
                modelo_final.predict_proba(x_train)[:, 1],
                costo_retencion=config.costo_retencion,
                margen_perdido=config.margen_perdido,
            )
    else:
        tabla_umbrales, umbral_optimo = tabla_umbral_economico(
            y_train,
            modelo_final.predict_proba(x_train)[:, 1],
            costo_retencion=config.costo_retencion,
            margen_perdido=config.margen_perdido,
        )

    umbral_final = config.umbral_abandono if config.umbral_abandono is not None else umbral_optimo
    # Asegurar compatibilidad estricta con (0, 1) de marketing-mcp
    umbral_final = float(min(max(umbral_final, 0.05), 0.95))

    y_pred_final = (prob_final >= umbral_final).astype(int)
    res_final_umbral = evaluar_predicciones(config.clasificador_abandono, y_test, y_pred_final, prob_final)
    pr_auc = float(average_precision_score(y_test, prob_final)) if len(np.unique(y_test)) > 1 else 0.0
    tn, fp, fn, tp = confusion_matrix(y_test, y_pred_final, labels=[0, 1]).ravel()

    importancias = calcular_importancia_variables(modelo_final, x_test, y_test)

    # Puntuacion de clientes vigentes al corte efectivo (inclusivo) sin datos personales
    df_actual = _construir_dataset_corte_compatible(
        clientes=clientes,
        ventas=ventas_corte,
        fecha_corte=corte_efectivo,
        horizonte_dias=config.horizonte_abandono_dias,
        detalle_venta=detalle_venta,
        productos=productos,
        incluir_etiqueta=False,
    )
    if not df_actual.empty:
        prob_actual = modelo_final.predict_proba(df_actual[list(CHURN_FEATURE_CATALOG)].astype(np.float32))[:, 1]
        clientes_riesgo = _generar_propuestas_retencion_compat(df_actual, prob_actual, umbral_final)
    else:
        clientes_riesgo = _generar_propuestas_retencion_compat(df_test, prob_final, umbral_final)

    onnx_bytes = _exportar_onnx_bytes(modelo_final, len(CHURN_FEATURE_CATALOG))

    feature_means = {
        col: round(float(x_train[col].mean()), 6) for col in CHURN_FEATURE_CATALOG
    }
    comparacion_dicts = [r.__dict__ for r in comparacion]

    # Contrato compatible con marketing-mcp (churnMetricsSchema) + detalle completo para reportes
    metrics_payload: dict[str, Any] = {
        "version": f"2.0.0-{corte_efectivo.isoformat()}",
        "fecha_corte": corte_efectivo.isoformat(),
        "horizonte_dias": int(config.horizonte_abandono_dias),
        "umbral": round(umbral_final, 4),
        "clasificador": NOMBRES_CLASIFICADOR_EXPORT[config.clasificador_abandono],
        "feature_names": list(CHURN_FEATURE_CATALOG),
        "feature_means": feature_means,
        "metricas": {
            "roc_auc": round(float(res_final_umbral.roc_auc), 4),
            "pr_auc": round(float(pr_auc), 4),
            "f1": round(float(res_final_umbral.f1), 4),
            "precision": round(float(res_final_umbral.precision), 4),
            "recall": round(float(res_final_umbral.recall), 4),
        },
        "matriz_confusion": {
            "tn": int(tn),
            "fp": int(fp),
            "fn": int(fn),
            "tp": int(tp),
        },
        "modelo_seleccionado": config.clasificador_abandono,
        "umbral_elegido": round(umbral_final, 4),
        "umbral_optimo_economico": round(float(umbral_optimo), 4),
        "fecha_corte_test": corte_test.isoformat(),
        "fechas_corte_train": [f.isoformat() for f in cortes_train],
        "tamanos": {
            "train": int(len(df_train)),
            "test": int(len(df_test)),
            "tasa_abandono_train": round(float(y_train.mean()), 4),
            "tasa_abandono_test": round(float(y_test.mean()), 4),
        },
        "comparacion_modelos": comparacion_dicts,
        "tabla_umbrales": tabla_umbrales,
        "importancia_variables": importancias,
        "total_clientes_en_riesgo": len(clientes_riesgo),
    }

    graficas = (
        _graficar_resultados_abandono(comparacion_dicts, tabla_umbrales, umbral_final)
        if config.generar_reportes
        else {}
    )

    salida = ResultadoEtapaAbandono(
        fecha_corte_efectiva=corte_efectivo,
        fecha_corte_test=corte_test,
        fechas_corte_train=cortes_train,
        clasificador_elegido=config.clasificador_abandono,
        umbral_elegido=round(umbral_final, 4),
        umbral_optimo_economico=round(float(umbral_optimo), 4),
        onnx_bytes=onnx_bytes,
        metrics_payload=metrics_payload,
        clientes_en_riesgo=clientes_riesgo,
        graficas_base64=graficas,
    )

    detalle = {
        "clasificador": config.clasificador_abandono,
        "umbral": salida.umbral_elegido,
        "roc_auc": metrics_payload["metricas"]["roc_auc"],
        "pr_auc": metrics_payload["metricas"]["pr_auc"],
        "f1": metrics_payload["metricas"]["f1"],
        "precision": metrics_payload["metricas"]["precision"],
        "recall": metrics_payload["metricas"]["recall"],
        "clientes_en_riesgo": len(clientes_riesgo),
        "tamano_onnx_bytes": len(onnx_bytes),
    }
    return salida, detalle
