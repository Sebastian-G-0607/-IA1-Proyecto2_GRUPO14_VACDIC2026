"""Validacion de contratos de Marketing y publicacion atomica versionada de artefactos."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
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
    ruta_manifest: Path
    ruta_release_dir: Path
    release_id: str


def _es_numero_finito(valor: Any) -> bool:
    return (
        isinstance(valor, (int, float))
        and not isinstance(valor, bool)
        and math.isfinite(float(valor))
    )


def _sha256_bytes(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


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


def _escribir_archivo_atomico(destino: Path, contenido: bytes) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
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


def _podar_releases_antiguos(releases_root: Path, conservar_id: str, max_conservados: int) -> None:
    if max_conservados < 1 or not releases_root.is_dir():
        return
    directorios = sorted(
        (
            d
            for d in releases_root.iterdir()
            if d.is_dir() and not d.name.startswith(".") and d.name != conservar_id
        ),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    permitidos_previos = max(0, max_conservados - 1)
    for antiguo in directorios[permitidos_previos:]:
        shutil.rmtree(antiguo, ignore_errors=True)


def publicar_modelos_atomico(
    models_dir: Path,
    resultado_abandono: ResultadoEtapaAbandono,
    resultado_reglas: ResultadoEtapaReglas,
    *,
    hook_pre_swap: Callable[[Path], None] | None = None,
    max_releases_conservados: int = 2,
) -> tuple[ResultadoPublicacion, dict[str, Any]]:
    """Publica una version inmutable completa en releases/<id> y conmuta manifest.json atomicamente."""
    # 1. Validacion estricta previa en memoria (si falla, no toca disco)
    validar_contrato_abandono(resultado_abandono.onnx_bytes, resultado_abandono.metrics_payload)
    try:
        validar_contrato_reglas(resultado_reglas.rules_payload, resultado_reglas.metrics_payload)
    except ValueError as exc:
        raise ErrorPublicacionModelos(f"Contrato invalido en artefactos de reglas: {exc}") from exc

    destino = Path(models_dir).resolve()
    destino.mkdir(parents=True, exist_ok=True)
    releases_root = destino / "releases"
    releases_root.mkdir(parents=True, exist_ok=True)

    abandono_dest = destino / "abandono"
    reglas_dest = destino / "reglas"

    release_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    release_rel = f"releases/{release_id}"
    release_dir = releases_root / release_id

    payloads_relativos: dict[str, bytes] = {
        "abandono/model.onnx": bytes(resultado_abandono.onnx_bytes),
        "abandono/metrics.json": (
            json.dumps(resultado_abandono.metrics_payload, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8"),
        "abandono/clientes_en_riesgo.json": (
            json.dumps(resultado_abandono.clientes_en_riesgo, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8"),
        "reglas/rules.json": (
            json.dumps(resultado_reglas.rules_payload, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8"),
        "reglas/metrics.json": (
            json.dumps(resultado_reglas.metrics_payload, indent=2, ensure_ascii=False) + "\n"
        ).encode("utf-8"),
    }

    manifest_payload = {
        "release_id": release_id,
        "release_dir": release_rel,
        "publicado_utc": datetime.now(timezone.utc).isoformat(),
        "abandono": {
            "version": resultado_abandono.metrics_payload["version"],
            "fecha_corte": resultado_abandono.metrics_payload["fecha_corte"],
            "clasificador": resultado_abandono.metrics_payload["clasificador"],
            "model_sha256": _sha256_bytes(payloads_relativos["abandono/model.onnx"]),
            "metrics_sha256": _sha256_bytes(payloads_relativos["abandono/metrics.json"]),
        },
        "reglas": {
            "version": resultado_reglas.metrics_payload["version"],
            "fecha_corte": resultado_reglas.metrics_payload["fecha_corte"],
            "algoritmo": resultado_reglas.metrics_payload["algoritmo"],
            "rules_sha256": _sha256_bytes(payloads_relativos["reglas/rules.json"]),
            "metrics_sha256": _sha256_bytes(payloads_relativos["reglas/metrics.json"]),
        },
    }
    manifest_bytes = (json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    ruta_manifest = destino / "manifest.json"

    staging_dir = Path(tempfile.mkdtemp(prefix=".staging_release_", dir=releases_root))
    archivos_compat: dict[Path, bytes] = {
        destino / rel: contenido for rel, contenido in payloads_relativos.items()
    }
    respaldo_previo: dict[Path, bytes | None] = {}
    archivos_compat_escritos: list[Path] = []
    release_publicado = False

    try:
        # 2. Escribir y revalidar el paquete completo en staging dentro de releases/
        for rel, payload in payloads_relativos.items():
            _escribir_bytes_fsync(staging_dir / rel, payload)

        validar_contrato_abandono(
            (staging_dir / "abandono" / "model.onnx").read_bytes(),
            json.loads((staging_dir / "abandono" / "metrics.json").read_text(encoding="utf-8")),
        )
        validar_contrato_reglas(
            json.loads((staging_dir / "reglas" / "rules.json").read_text(encoding="utf-8")),
            json.loads((staging_dir / "reglas" / "metrics.json").read_text(encoding="utf-8")),
        )

        if hook_pre_swap is not None:
            hook_pre_swap(staging_dir)

        # 3. Promover staging al directorio inmutable releases/<release_id>
        os.replace(staging_dir, release_dir)
        release_publicado = True

        # 4. Respaldar y actualizar copias de compatibilidad en raiz (models/abandono, models/reglas)
        for ruta_final in [*archivos_compat.keys(), ruta_manifest]:
            respaldo_previo[ruta_final] = ruta_final.read_bytes() if ruta_final.is_file() else None

        for ruta_final, payload in archivos_compat.items():
            _escribir_archivo_atomico(ruta_final, payload)
            archivos_compat_escritos.append(ruta_final)

        # 5. Punto unico de activacion atomica: manifest.json apuntando al directorio inmutable
        _escribir_archivo_atomico(ruta_manifest, manifest_bytes)
        archivos_compat_escritos.append(ruta_manifest)

        # 6. Limpiar artefacto legado incompatible y podar releases antiguos ya fuera de uso
        legado_onnx = abandono_dest / "modelo_abandono.onnx"
        if legado_onnx.is_file():
            legado_onnx.unlink(missing_ok=True)
        _podar_releases_antiguos(releases_root, release_id, max_releases_conservados)
    except Exception as exc:
        # Rollback integro de copias en raiz y eliminacion del release fallido
        for ruta_mod in reversed(archivos_compat_escritos):
            previo = respaldo_previo.get(ruta_mod)
            if previo is None:
                ruta_mod.unlink(missing_ok=True)
            else:
                _escribir_archivo_atomico(ruta_mod, previo)

        if release_publicado and release_dir.exists():
            shutil.rmtree(release_dir, ignore_errors=True)
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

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
        ruta_manifest=ruta_manifest,
        ruta_release_dir=release_dir,
        release_id=release_id,
    )
    detalle = {
        "release_id": release_id,
        "release_dir": release_rel,
        "models_dir": str(destino),
        "manifest": str(ruta_manifest),
        "abandono_onnx": str(salida.ruta_abandono_onnx),
        "abandono_metrics": str(salida.ruta_abandono_metrics),
        "reglas_json": str(salida.ruta_reglas_json),
        "reglas_metrics": str(salida.ruta_reglas_metrics),
    }
    return salida, detalle
