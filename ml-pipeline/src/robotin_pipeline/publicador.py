"""Validacion de contratos de Marketing y publicacion atomica de artefactos."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import numpy as np
import onnxruntime as ort
from reglas_asociacion.exportador import validar_contrato_artefactos as validar_contrato_reglas

from robotin_pipeline.etapa_abandono import CHURN_FEATURE_CATALOG, ResultadoEtapaAbandono
from robotin_pipeline.etapa_reglas import ResultadoEtapaReglas

_PATRON_FECHA_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_CATALOGO_FEATURES = set(CHURN_FEATURE_CATALOG)


class ErrorPublicacionModelos(RuntimeError):
    """Error lanzado cuando un artefacto no cumple contrato o falla la publicacion atomica."""


@dataclass(frozen=True)
class ResultadoPublicacion:
    """Rutas publicadas de forma atomica para consumo por marketing-mcp."""

    models_dir: Path
    ruta_abandono_onnx: Path
    ruta_abandono_metrics: Path
    ruta_abandono_riesgo: Path
    ruta_reglas_json: Path
    ruta_reglas_metrics: Path


def _es_numero_finito(valor: Any) -> bool:
    return (
        isinstance(valor, (int, float))
        and not isinstance(valor, bool)
        and math.isfinite(float(valor))
    )


def validar_contrato_abandono(onnx_bytes: bytes, metrics_payload: dict[str, Any]) -> None:
    """Valida que los artefactos de abandono cumplan el contrato estricto de marketing-mcp."""
    if not isinstance(onnx_bytes, (bytes, bytearray)) or len(onnx_bytes) == 0:
        raise ErrorPublicacionModelos("El modelo ONNX de abandono esta vacio.")

    for campo_str in ("version", "clasificador"):
        val = metrics_payload.get(campo_str)
        if not isinstance(val, str) or not val.strip():
            raise ErrorPublicacionModelos(f"metrics.json de abandono: '{campo_str}' debe ser texto no vacio.")

    fecha_corte = metrics_payload.get("fecha_corte")
    if not isinstance(fecha_corte, str) or not _PATRON_FECHA_ISO.fullmatch(fecha_corte):
        raise ErrorPublicacionModelos("metrics.json de abandono: 'fecha_corte' debe tener formato YYYY-MM-DD.")

    horizonte = metrics_payload.get("horizonte_dias")
    if not isinstance(horizonte, int) or isinstance(horizonte, bool) or horizonte <= 0:
        raise ErrorPublicacionModelos("metrics.json de abandono: 'horizonte_dias' debe ser entero positivo.")

    umbral = metrics_payload.get("umbral")
    if not _es_numero_finito(umbral) or not (0.0 < float(umbral) < 1.0):
        raise ErrorPublicacionModelos(
            f"metrics.json de abandono: 'umbral' debe estar estrictamente entre 0 y 1 ({umbral!r})."
        )

    feature_names = metrics_payload.get("feature_names")
    if not isinstance(feature_names, list) or not feature_names:
        raise ErrorPublicacionModelos("metrics.json de abandono: 'feature_names' debe ser lista no vacia.")
    if len(set(feature_names)) != len(feature_names):
        raise ErrorPublicacionModelos("metrics.json de abandono: 'feature_names' contiene duplicados.")
    desconocidas = [f for f in feature_names if f not in _CATALOGO_FEATURES]
    if desconocidas:
        raise ErrorPublicacionModelos(
            f"metrics.json de abandono: variables fuera del catalogo de marketing-mcp: {desconocidas}"
        )

    feature_means = metrics_payload.get("feature_means")
    if not isinstance(feature_means, dict):
        raise ErrorPublicacionModelos("metrics.json de abandono: 'feature_means' debe ser un objeto.")
    for feat in feature_names:
        if feat not in feature_means or not _es_numero_finito(feature_means[feat]):
            raise ErrorPublicacionModelos(
                f"metrics.json de abandono: falta media numerica finita para '{feat}'."
            )

    metricas = metrics_payload.get("metricas")
    if not isinstance(metricas, dict):
        raise ErrorPublicacionModelos("metrics.json de abandono: 'metricas' debe ser un objeto.")
    for clave in ("roc_auc", "pr_auc", "f1", "precision", "recall"):
        if clave not in metricas or not _es_numero_finito(metricas[clave]):
            raise ErrorPublicacionModelos(f"metrics.json de abandono: falta metrica finita '{clave}'.")

    cm = metrics_payload.get("matriz_confusion")
    if not isinstance(cm, dict):
        raise ErrorPublicacionModelos("metrics.json de abandono: 'matriz_confusion' debe ser un objeto.")
    for clave in ("tn", "fp", "fn", "tp"):
        val = cm.get(clave)
        if not isinstance(val, int) or isinstance(val, bool) or val < 0:
            raise ErrorPublicacionModelos(
                f"metrics.json de abandono: 'matriz_confusion.{clave}' debe ser entero >= 0."
            )

    # Validar carga e inferencia real con onnxruntime [2, F] float32 -> [2, 2] float32
    try:
        sesion = ort.InferenceSession(bytes(onnx_bytes))
    except Exception as exc:  # noqa: BLE001
        raise ErrorPublicacionModelos(f"No se pudo abrir el modelo ONNX con onnxruntime: {exc}") from exc

    entradas = sesion.get_inputs()
    if not entradas:
        raise ErrorPublicacionModelos("El modelo ONNX no declara tensores de entrada.")

    fila_media = [float(feature_means[f]) for f in feature_names]
    lote = np.array([fila_media, [v * 1.1 for v in fila_media]], dtype=np.float32)
    try:
        salidas = sesion.run(None, {entradas[0].name: lote})
    except Exception as exc:  # noqa: BLE001
        raise ErrorPublicacionModelos(f"Fallo la inferencia de verificacion ONNX: {exc}") from exc

    nombres_salida = [o.name for o in sesion.get_outputs()]
    mapa_salidas = dict(zip(nombres_salida, salidas))
    cand = mapa_salidas.get("probabilities")
    if cand is None:
        cand = next(
            (
                arr
                for arr in salidas
                if isinstance(arr, np.ndarray)
                and arr.dtype == np.float32
                and arr.shape == (2, 2)
            ),
            None,
        )
    if (
        not isinstance(cand, np.ndarray)
        or cand.dtype != np.float32
        or cand.shape != (2, 2)
        or not np.all(np.isfinite(cand))
    ):
        raise ErrorPublicacionModelos(
            "El modelo ONNX no devolvio un tensor float32 finito de probabilidades con forma [N, 2]."
        )


def _escribir_bytes_fsync(ruta: Path, contenido: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("wb") as fh:
        fh.write(contenido)
        fh.flush()
        os.fsync(fh.fileno())


def _escribir_json_fsync(ruta: Path, datos: Any) -> None:
    texto = json.dumps(datos, indent=2, ensure_ascii=False) + "\n"
    _escribir_bytes_fsync(ruta, texto.encode("utf-8"))


def publicar_modelos_atomico(
    models_dir: Path,
    resultado_abandono: ResultadoEtapaAbandono,
    resultado_reglas: ResultadoEtapaReglas,
    *,
    hook_pre_swap: Callable[[Path], None] | None = None,
) -> tuple[ResultadoPublicacion, dict[str, Any]]:
    """Valida todos los artefactos en staging y reemplaza models/abandono y models/reglas de forma atomica."""
    # 1. Validacion estricta previa en memoria (si falla, no toca disco)
    validar_contrato_abandono(resultado_abandono.onnx_bytes, resultado_abandono.metrics_payload)
    try:
        validar_contrato_reglas(resultado_reglas.rules_payload, resultado_reglas.metrics_payload)
    except ValueError as exc:
        raise ErrorPublicacionModelos(f"Contrato invalido en artefactos de reglas: {exc}") from exc

    destino = Path(models_dir).resolve()
    destino.mkdir(parents=True, exist_ok=True)

    staging_dir = Path(tempfile.mkdtemp(prefix=".staging_models_", dir=destino))
    backup_dir = Path(tempfile.mkdtemp(prefix=".backup_models_", dir=destino))

    abandono_dest = destino / "abandono"
    reglas_dest = destino / "reglas"
    abandono_stage = staging_dir / "abandono"
    reglas_stage = staging_dir / "reglas"
    abandono_bak = backup_dir / "abandono"
    reglas_bak = backup_dir / "reglas"

    abandono_movido_a_bak = False
    reglas_movido_a_bak = False

    try:
        # 2. Escribir todo en staging y revalidar en disco
        _escribir_bytes_fsync(abandono_stage / "model.onnx", resultado_abandono.onnx_bytes)
        _escribir_json_fsync(abandono_stage / "metrics.json", resultado_abandono.metrics_payload)
        _escribir_json_fsync(
            abandono_stage / "clientes_en_riesgo.json", resultado_abandono.clientes_en_riesgo
        )

        _escribir_json_fsync(reglas_stage / "rules.json", resultado_reglas.rules_payload)
        _escribir_json_fsync(reglas_stage / "metrics.json", resultado_reglas.metrics_payload)

        # Revalidacion de lectura desde disco antes de tocar versiones activas
        validar_contrato_abandono(
            (abandono_stage / "model.onnx").read_bytes(),
            json.loads((abandono_stage / "metrics.json").read_text(encoding="utf-8")),
        )
        validar_contrato_reglas(
            json.loads((reglas_stage / "rules.json").read_text(encoding="utf-8")),
            json.loads((reglas_stage / "metrics.json").read_text(encoding="utf-8")),
        )

        if hook_pre_swap is not None:
            hook_pre_swap(staging_dir)

        # 3. Intercambio transaccional con respaldo y rollback completo ante cualquier error
        if abandono_dest.exists():
            os.replace(abandono_dest, abandono_bak)
            abandono_movido_a_bak = True
        if reglas_dest.exists():
            os.replace(reglas_dest, reglas_bak)
            reglas_movido_a_bak = True

        os.replace(abandono_stage, abandono_dest)
        os.replace(reglas_stage, reglas_dest)

        # 4. Solo tras confirmar ambos directorios, limpiar respaldos temporales
        shutil.rmtree(backup_dir, ignore_errors=True)
        shutil.rmtree(staging_dir, ignore_errors=True)
    except Exception as exc:
        # Rollback: restaurar versiones previas funcionales si fueron desplazadas
        if abandono_dest.exists() and abandono_movido_a_bak:
            shutil.rmtree(abandono_dest, ignore_errors=True)
        if reglas_dest.exists() and reglas_movido_a_bak:
            shutil.rmtree(reglas_dest, ignore_errors=True)

        if abandono_movido_a_bak and abandono_bak.exists():
            os.replace(abandono_bak, abandono_dest)
        if reglas_movido_a_bak and reglas_bak.exists():
            os.replace(reglas_bak, reglas_dest)

        shutil.rmtree(staging_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
        if isinstance(exc, ErrorPublicacionModelos):
            raise
        raise ErrorPublicacionModelos(f"Error al publicar artefactos de modelos: {exc}") from exc

    salida = ResultadoPublicacion(
        models_dir=destino,
        ruta_abandono_onnx=abandono_dest / "model.onnx",
        ruta_abandono_metrics=abandono_dest / "metrics.json",
        ruta_abandono_riesgo=abandono_dest / "clientes_en_riesgo.json",
        ruta_reglas_json=reglas_dest / "rules.json",
        ruta_reglas_metrics=reglas_dest / "metrics.json",
    )
    detalle = {
        "models_dir": str(destino),
        "abandono_onnx": str(salida.ruta_abandono_onnx),
        "abandono_metrics": str(salida.ruta_abandono_metrics),
        "reglas_json": str(salida.ruta_reglas_json),
        "reglas_metrics": str(salida.ruta_reglas_metrics),
    }
    return salida, detalle
