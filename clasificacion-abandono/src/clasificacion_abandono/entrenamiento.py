"""Entrenamiento, validación temporal, análisis económico y exportación ONNX."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from skl2onnx import convert_sklearn
from skl2onnx.common.data_types import FloatTensorType
from sklearn.ensemble import RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

from clasificacion_abandono.features import COLUMNAS_FEATURES


@dataclass(frozen=True)
class ResultadoModelo:
    nombre: str
    precision: float
    recall: float
    f1: float
    roc_auc: float
    matriz_confusion: list[list[int]]


def evaluar_predicciones(
    nombre: str,
    y_true: np.ndarray,
    y_pred: np.ndarray,
    y_prob: np.ndarray,
) -> ResultadoModelo:
    """Calcula métricas de clasificación enfocadas en la clase abandono (1)."""
    auc = float(roc_auc_score(y_true, y_prob)) if len(np.unique(y_true)) > 1 else 0.0
    cm = confusion_matrix(y_true, y_pred, labels=[0, 1]).tolist()
    return ResultadoModelo(
        nombre=nombre,
        precision=round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
        recall=round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
        f1=round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
        roc_auc=round(auc, 4),
        matriz_confusion=cm,
    )


def construir_modelos() -> dict[str, Any]:
    """Devuelve los tres clasificadores con manejo de desbalance de clases."""
    return {
        "regresion_logistica": Pipeline(
            [
                ("scaler", StandardScaler()),
                (
                    "clf",
                    LogisticRegression(
                        class_weight="balanced",
                        max_iter=1000,
                        random_state=42,
                    ),
                ),
            ]
        ),
        "arbol_decision": DecisionTreeClassifier(
            max_depth=5,
            min_samples_leaf=10,
            class_weight="balanced",
            random_state=42,
        ),
        "bosque_aleatorio": RandomForestClassifier(
            n_estimators=200,
            max_depth=8,
            min_samples_leaf=5,
            class_weight="balanced",
            random_state=42,
            n_jobs=-1,
        ),
    }


def tabla_umbral_economico(
    y_true: np.ndarray,
    y_prob: np.ndarray,
    costo_retencion: float = 25.0,
    margen_perdido: float = 150.0,
) -> tuple[list[dict[str, Any]], float]:
    """Evalúa umbrales de 0.10 a 0.90 y retorna la tabla y el umbral de menor costo total."""
    filas: list[dict[str, Any]] = []
    mejor_umbral = 0.5
    menor_costo = float("inf")

    for u in np.round(np.arange(0.10, 0.91, 0.05), 2):
        y_pred = (y_prob >= u).astype(int)
        tn, fp, fn, tp = confusion_matrix(y_true, y_pred, labels=[0, 1]).ravel()
        costo_campana = float((tp + fp) * costo_retencion)
        costo_fugas = float(fn * margen_perdido)
        costo_total = costo_campana + costo_fugas

        filas.append(
            {
                "umbral": float(u),
                "precision": round(float(precision_score(y_true, y_pred, zero_division=0)), 4),
                "recall": round(float(recall_score(y_true, y_pred, zero_division=0)), 4),
                "f1": round(float(f1_score(y_true, y_pred, zero_division=0)), 4),
                "clientes_contactados": int(tp + fp),
                "falsos_negativos": int(fn),
                "costo_total": round(costo_total, 2),
            }
        )
        if costo_total < menor_costo:
            menor_costo = costo_total
            mejor_umbral = float(u)

    return filas, mejor_umbral


def calcular_importancia_variables(
    modelo: Any,
    x_test: pd.DataFrame,
    y_test: np.ndarray,
) -> list[dict[str, float | str]]:
    """Calcula la importancia por permutación en lenguaje claro."""
    res = permutation_importance(
        modelo,
        x_test,
        y_test,
        n_repeats=10,
        random_state=42,
        scoring="roc_auc",
    )
    importancias = [
        {"variable": col, "importancia": round(float(imp), 4)}
        for col, imp in zip(x_test.columns, res.importances_mean)
    ]
    return sorted(importancias, key=lambda x: float(x["importancia"]), reverse=True)


def exportar_onnx(modelo: Any, ruta_onnx: Path) -> None:
    """Exporta el modelo entrenado a formato ONNX sin ZipMap."""
    ruta_onnx.parent.mkdir(parents=True, exist_ok=True)
    tipo_inicial = [("float_input", FloatTensorType([None, len(COLUMNAS_FEATURES)]))]
    opciones = {id(modelo): {"zipmap": False}}
    if isinstance(modelo, Pipeline):
        opciones = {id(modelo.steps[-1][1]): {"zipmap": False}}
    onnx_model = convert_sklearn(modelo, initial_types=tipo_inicial, options=opciones)
    ruta_onnx.write_bytes(onnx_model.SerializeToString())


def generar_propuestas_retencion(
    df_test: pd.DataFrame,
    y_prob: np.ndarray,
    umbral: float,
) -> list[dict[str, Any]]:
    """Agrupa clientes en riesgo por perfil y asigna campaña de retención."""
    df = df_test.copy()
    df["probabilidad_abandono"] = np.round(y_prob, 4)
    en_riesgo = df[df["probabilidad_abandono"] >= umbral].copy()
    if en_riesgo.empty:
        return []

    mediana_monto = float(en_riesgo["monto_total"].median())
    en_riesgo["segmento_valor"] = np.where(
        en_riesgo["monto_total"] >= mediana_monto,
        "Alto valor",
        "Valor estándar",
    )
    en_riesgo["campana_propuesta"] = np.where(
        en_riesgo["segmento_valor"] == "Alto valor",
        "Cupón 15% + contacto personalizado de fidelización",
        "Recordatorio automático + descuento 10% en próxima compra",
    )

    cols = [
        "cliente_id",
        "probabilidad_abandono",
        "recencia_dias",
        "frecuencia_total",
        "monto_total",
        "afiliado_lealtad",
        "segmento_valor",
        "campana_propuesta",
    ]
    return (
        en_riesgo[cols]
        .sort_values("probabilidad_abandono", ascending=False)
        .to_dict(orient="records")
    )


def ejecutar_entrenamiento(
    df_train: pd.DataFrame,
    df_test: pd.DataFrame,
    clasificador_elegido: str = "bosque_aleatorio",
    umbral_manual: float | None = None,
    costo_retencion: float = 25.0,
    margen_perdido: float = 150.0,
    directorio_salida: Path = Path("models/abandono"),
) -> dict[str, Any]:
    """Entrena, compara modelos, exporta el seleccionado a ONNX y guarda metrics.json."""
    x_train = df_train[list(COLUMNAS_FEATURES)].astype(np.float32)
    y_train = df_train["abandono"].to_numpy(dtype=int)
    x_test = df_test[list(COLUMNAS_FEATURES)].astype(np.float32)
    y_test = df_test["abandono"].to_numpy(dtype=int)

    resultados: list[ResultadoModelo] = []

    # Línea base heurística: > 45 días sin comprar
    y_pred_base = (df_test["recencia_dias"].to_numpy() > 45.0).astype(int)
    y_prob_base = np.clip(df_test["recencia_dias"].to_numpy() / 90.0, 0.0, 1.0)
    resultados.append(evaluar_predicciones("linea_base_45d", y_test, y_pred_base, y_prob_base))

    modelos = construir_modelos()
    if clasificador_elegido not in modelos:
        raise ValueError(f"Clasificador no soportado: {clasificador_elegido}")

    modelos_entrenados: dict[str, Any] = {}
    probs_test: dict[str, np.ndarray] = {}

    for nombre, modelo in modelos.items():
        modelo.fit(x_train, y_train)
        prob = modelo.predict_proba(x_test)[:, 1]
        pred = (prob >= 0.5).astype(int)
        resultados.append(evaluar_predicciones(nombre, y_test, pred, prob))
        modelos_entrenados[nombre] = modelo
        probs_test[nombre] = prob

    modelo_final = modelos_entrenados[clasificador_elegido]
    prob_final = probs_test[clasificador_elegido]

    tabla_umbrales, umbral_optimo = tabla_umbral_economico(
        y_test, prob_final, costo_retencion=costo_retencion, margen_perdido=margen_perdido
    )
    umbral_final = umbral_manual if umbral_manual is not None else umbral_optimo

    importancias = calcular_importancia_variables(modelo_final, x_test, y_test)
    clientes_riesgo = generar_propuestas_retencion(df_test, prob_final, umbral_final)

    directorio_salida.mkdir(parents=True, exist_ok=True)
    exportar_onnx(modelo_final, directorio_salida / "modelo_abandono.onnx")

    resumen = {
        "modelo_seleccionado": clasificador_elegido,
        "umbral_elegido": umbral_final,
        "umbral_optimo_economico": umbral_optimo,
        "fecha_corte_test": str(df_test["fecha_corte"].iloc[0]),
        "features": list(COLUMNAS_FEATURES),
        "tamanos": {
            "train": int(len(df_train)),
            "test": int(len(df_test)),
            "tasa_abandono_train": round(float(y_train.mean()), 4),
            "tasa_abandono_test": round(float(y_test.mean()), 4),
        },
        "comparacion_modelos": [r.__dict__ for r in resultados],
        "tabla_umbrales": tabla_umbrales,
        "importancia_variables": importancias,
        "total_clientes_en_riesgo": len(clientes_riesgo),
    }

    (directorio_salida / "metrics.json").write_text(
        json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (directorio_salida / "clientes_en_riesgo.json").write_text(
        json.dumps(clientes_riesgo, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return resumen
