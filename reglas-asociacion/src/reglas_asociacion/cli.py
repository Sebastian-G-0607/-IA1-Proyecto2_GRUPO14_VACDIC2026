"""CLI parametrizable y punto de entrada Python para el Módulo 12 e integración con ml-pipeline."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from reglas_asociacion.canastas import (
    NivelAgrupacion,
    construir_canastas,
    resumir_comparacion_niveles,
)
from reglas_asociacion.datos import (
    cargar_tablas_csv,
    cargar_tablas_postgres,
    cargar_tablas_sql_copy,
    construir_catalogo_vivo,
    filtrar_hasta_fecha_corte,
    normalizar_tablas,
)
from reglas_asociacion.evaluacion import evaluar_temporal
from reglas_asociacion.exportador import exportar_artefactos_atomico, generar_reporte_html
from reglas_asociacion.mineria import AlgoritmoMineria, minar_reglas
from reglas_asociacion.negocio import (
    analizar_asociacion_no_evidente,
    generar_propuestas_comerciales,
    resumir_filtros_negocio,
)


def ejecutar_pipeline_reglas(
    *,
    tablas: Mapping[str, pd.DataFrame] | None = None,
    db_url: str | None = None,
    sql_path: Path | None = None,
    csv_dir: Path | None = None,
    esquema: str = "farmacia",
    fecha_corte: str | None = None,
    algoritmo: AlgoritmoMineria = "fpgrowth",
    nivel: NivelAgrupacion = "producto",
    min_support: float = 0.01,
    min_confidence: float = 0.2,
    min_lift: float = 1.0,
    max_len: int | None = 3,
    semanas_test: int = 8,
    top_k: int = 5,
    version: str = "1.0.0",
    salida_dir: Path | None = None,
    reporte_html: Path | None = None,
) -> dict[str, Any]:
    """Ejecuta minería, evaluación temporal, negocio y exportación atómica opcional."""
    inicio = time.perf_counter()

    fuentes_activas = sum(
        x is not None for x in (tablas, db_url if db_url else None, sql_path, csv_dir)
    )
    if fuentes_activas != 1:
        raise ValueError(
            "Debe indicar exactamente una fuente de datos: tablas, db_url, sql_path o csv_dir."
        )

    if tablas is not None:
        datos_raw = normalizar_tablas(tablas)
    elif db_url:
        datos_raw = cargar_tablas_postgres(db_url, esquema=esquema, fecha_corte=fecha_corte)
    elif sql_path is not None:
        datos_raw = cargar_tablas_sql_copy(sql_path, esquema=esquema)
    else:
        assert csv_dir is not None
        datos_raw = cargar_tablas_csv(csv_dir)

    datos, corte_efectivo = filtrar_hasta_fecha_corte(datos_raw, fecha_corte)
    catalogo_vivo = construir_catalogo_vivo(datos, fecha_corte=corte_efectivo)

    comparacion_niveles = resumir_comparacion_niveles(
        datos["venta"], datos["detalle_venta"], datos["producto"]
    )
    canastas_res = construir_canastas(
        datos["venta"], datos["detalle_venta"], datos["producto"], nivel=nivel
    )
    if nivel != "producto":
        raise ValueError(
            "La exportación hacia marketing-mcp requiere nivel='producto' para mantener "
            "trazabilidad por producto_id (receta, inventario y margen)."
        )

    mineria = minar_reglas(
        canastas_res.matriz,
        datos["producto"],
        algoritmo=algoritmo,
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
        max_len=max_len,
    )

    evaluacion = evaluar_temporal(
        datos["venta"],
        datos["detalle_venta"],
        datos["producto"],
        catalogo_vivo,
        algoritmo=algoritmo,
        min_support=min_support,
        min_confidence=min_confidence,
        min_lift=min_lift,
        max_len=max_len,
        semanas_test=semanas_test,
        k=top_k,
    )

    filtros_negocio = resumir_filtros_negocio(mineria.reglas, catalogo_vivo)
    propuestas = generar_propuestas_comerciales(mineria.reglas, catalogo_vivo, min_propuestas=3)
    causal = analizar_asociacion_no_evidente(mineria.reglas, datos)

    duracion = round(time.perf_counter() - inicio, 4)

    rules_payload: dict[str, Any] = {
        "version": version,
        "fecha_corte": corte_efectivo,
        "reglas": mineria.reglas,
    }
    metrics_payload: dict[str, Any] = {
        "version": version,
        "fecha_corte": corte_efectivo,
        "algoritmo": algoritmo,
        "nivel_agrupacion": nivel,
        "total_transacciones": canastas_res.total_transacciones,
        "transacciones_multilinea": canastas_res.transacciones_multilinea,
        "tamano_promedio_canasta": canastas_res.tamano_promedio,
        "distribucion_tamanos_canasta": {
            str(k): v for k, v in canastas_res.distribucion_tamanos.items()
        },
        "total_reglas": len(mineria.reglas),
        "itemsets_frecuentes": mineria.itemsets_frecuentes,
        "reglas_candidatas_antes_lift": mineria.reglas_candidatas_antes_lift,
        "reglas_descartadas_lift_le_1": mineria.reglas_descartadas_lift_le_1,
        "parametros": {
            "min_support": min_support,
            "min_confidence": min_confidence,
            "min_lift": min_lift,
            "max_len": max_len,
            "semanas_test": semanas_test,
            "top_k": top_k,
        },
        "comparacion_niveles": comparacion_niveles,
        "evaluacion_temporal": evaluacion,
        "resumen_filtros_negocio": filtros_negocio,
        "propuestas_comerciales": propuestas,
        "asociacion_no_evidente": causal,
        "tiempo_ejecucion_seg": duracion,
    }

    rutas: dict[str, str] = {}
    if salida_dir is not None:
        r_rules, r_metrics = exportar_artefactos_atomico(
            Path(salida_dir), rules_payload, metrics_payload
        )
        rutas["rules_json"] = str(r_rules)
        rutas["metrics_json"] = str(r_metrics)

    if reporte_html is not None:
        r_html = generar_reporte_html(Path(reporte_html), rules_payload, metrics_payload)
        rutas["reporte_html"] = str(r_html)

    return {
        "rules": rules_payload,
        "metrics": metrics_payload,
        "rutas": rutas,
    }


def _env_float(nombre: str, defecto: float) -> float:
    crudo = os.environ.get(nombre, "").strip()
    return float(crudo) if crudo else defecto


def _env_int(nombre: str, defecto: int) -> int:
    crudo = os.environ.get(nombre, "").strip()
    return int(crudo) if crudo else defecto


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Mina reglas de asociación, evalúa temporalmente y exporta hacia models/reglas/."
    )
    parser.add_argument(
        "--db-url",
        default=os.environ.get("DB_URL") or os.environ.get("DATABASE_URL") or "",
        help="DSN de PostgreSQL (o variable de entorno DB_URL / DATABASE_URL).",
    )
    parser.add_argument("--sql-path", type=Path, default=None, help="Dump SQL con bloques COPY.")
    parser.add_argument("--csv-dir", type=Path, default=None, help="Directorio con CSVs UTF-8.")
    parser.add_argument("--esquema", default=os.environ.get("REGLAS_ESQUEMA", "farmacia"))
    parser.add_argument("--fecha-corte", default=os.environ.get("REGLAS_FECHA_CORTE", "") or None)
    parser.add_argument(
        "--algoritmo",
        default=os.environ.get("REGLAS_ALGORITMO", "fpgrowth"),
        choices=("fpgrowth", "apriori"),
    )
    parser.add_argument("--min-support", type=float, default=_env_float("REGLAS_MIN_SUPPORT", 0.01))
    parser.add_argument(
        "--min-confidence", type=float, default=_env_float("REGLAS_MIN_CONFIDENCE", 0.2)
    )
    parser.add_argument("--min-lift", type=float, default=_env_float("REGLAS_MIN_LIFT", 1.0))
    parser.add_argument("--max-len", type=int, default=_env_int("REGLAS_MAX_LEN", 3))
    parser.add_argument("--semanas-test", type=int, default=_env_int("REGLAS_SEMANAS_TEST", 8))
    parser.add_argument("--top-k", type=int, default=_env_int("REGLAS_TOP_K", 5))
    parser.add_argument("--version", default=os.environ.get("REGLAS_VERSION", "1.0.0"))
    parser.add_argument("--salida", type=Path, default=Path("models/reglas"))
    parser.add_argument("--reporte-html", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    db_url = args.db_url.strip() or None
    if not any((db_url, args.sql_path, args.csv_dir)):
        raise SystemExit(
            "Error: proporcione --db-url (o DB_URL / DATABASE_URL), --sql-path o --csv-dir."
        )

    resultado = ejecutar_pipeline_reglas(
        db_url=db_url,
        sql_path=args.sql_path,
        csv_dir=args.csv_dir,
        esquema=args.esquema,
        fecha_corte=args.fecha_corte,
        algoritmo=args.algoritmo,
        min_support=args.min_support,
        min_confidence=args.min_confidence,
        min_lift=args.min_lift,
        max_len=args.max_len,
        semanas_test=args.semanas_test,
        top_k=args.top_k,
        version=args.version,
        salida_dir=args.salida,
        reporte_html=args.reporte_html,
    )

    resumen = {
        "fecha_corte": resultado["metrics"]["fecha_corte"],
        "algoritmo": resultado["metrics"]["algoritmo"],
        "total_transacciones": resultado["metrics"]["total_transacciones"],
        "total_reglas": resultado["metrics"]["total_reglas"],
        "reglas_descartadas_lift_le_1": resultado["metrics"]["reglas_descartadas_lift_le_1"],
        "rutas": resultado["rutas"],
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
