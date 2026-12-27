"""Interfaz de linea de comandos para ejecutar el pipeline con un solo comando."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from robotin_pipeline.config import (
    ALGORITMOS_REGLAS_VALIDOS,
    CLASIFICADORES_ABANDONO_VALIDOS,
    MODELOS_PRONOSTICO_VALIDOS,
    ErrorConfiguracionPipeline,
    cargar_configuracion,
)
from robotin_pipeline.orquestador import ejecutar_pipeline


def construir_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="robotin-pipeline",
        description="Ejecuta el pipeline parametrizado de analitica y modelos de Robotin.",
    )
    parser.add_argument("--config", type=Path, default=None, help="Archivo JSON con parametros externos.")
    parser.add_argument("--env-file", type=Path, default=None, help="Archivo .env con variables de entorno.")
    parser.add_argument("--db-url", default=None, help="Cadena de conexion PostgreSQL (modo solo lectura).")
    parser.add_argument("--db-schema", default=None, help="Esquema PostgreSQL (por defecto farmacia).")
    parser.add_argument("--sql-path", type=Path, default=None, help="Script SQL alternativo como fuente de datos.")
    parser.add_argument("--csv-dir", type=Path, default=None, help="Directorio CSV alternativo como fuente de datos.")
    parser.add_argument("--fecha-inicio", default=None, help="Fecha inicial YYYY-MM-DD (opcional).")
    parser.add_argument("--fecha-corte", default=None, help="Fecha de corte YYYY-MM-DD (opcional).")
    parser.add_argument(
        "--fechas-corte-train-abandono",
        default=None,
        help="Lista de fechas YYYY-MM-DD separadas por coma para entrenamiento de abandono.",
    )
    parser.add_argument(
        "--fecha-corte-test-abandono",
        default=None,
        help="Fecha YYYY-MM-DD de prueba temporal para clasificacion de abandono.",
    )
    parser.add_argument("--horizonte-semanas", "--horizonte", dest="horizonte_semanas", type=int, default=None)
    parser.add_argument("--horizonte-abandono-dias", type=int, default=None)
    parser.add_argument(
        "--modelo-pronostico",
        "--modelo",
        dest="modelo_pronostico",
        choices=list(MODELOS_PRONOSTICO_VALIDOS),
        default=None,
    )
    parser.add_argument(
        "--clasificador-abandono",
        choices=list(CLASIFICADORES_ABANDONO_VALIDOS),
        default=None,
    )
    parser.add_argument("--umbral-abandono", type=float, default=None)
    parser.add_argument("--min-support", type=float, default=None)
    parser.add_argument("--min-confidence", type=float, default=None)
    parser.add_argument("--min-lift", type=float, default=None)
    parser.add_argument("--algoritmo-reglas", choices=list(ALGORITMOS_REGLAS_VALIDOS), default=None)
    parser.add_argument("--stock-seguridad", dest="factor_stock_seguridad", type=float, default=None)
    parser.add_argument("--costo-retencion", type=float, default=None)
    parser.add_argument("--margen-perdido", type=float, default=None)
    parser.add_argument("--reportes-dir", "--output-dir", dest="reportes_dir", type=Path, default=None)
    parser.add_argument("--models-dir", type=Path, default=None)
    parser.add_argument("--semilla", type=int, default=None)
    parser.add_argument("--sin-publicar", action="store_true", help="No publica artefactos en models/.")
    parser.add_argument("--sin-reportes", action="store_true", help="Omite la generacion de reportes HTML.")
    parser.add_argument(
        "--solo-validar",
        action="store_true",
        help="Valida la configuracion y muestra el resumen sin ejecutar las etapas.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = construir_parser()
    args = parser.parse_args(argv)

    env_default = Path(__file__).resolve().parents[2] / ".env"
    env_file = args.env_file if args.env_file is not None else (env_default if env_default.is_file() else None)

    overrides = {
        "database_url": args.db_url,
        "db_schema": args.db_schema,
        "fuente_sql": args.sql_path,
        "fuente_csv_dir": args.csv_dir,
        "fecha_inicio": args.fecha_inicio,
        "fecha_corte": args.fecha_corte,
        "fechas_corte_train_abandono": args.fechas_corte_train_abandono,
        "fecha_corte_test_abandono": args.fecha_corte_test_abandono,
        "horizonte_semanas": args.horizonte_semanas,
        "horizonte_abandono_dias": args.horizonte_abandono_dias,
        "modelo_pronostico": args.modelo_pronostico,
        "clasificador_abandono": args.clasificador_abandono,
        "umbral_abandono": args.umbral_abandono,
        "min_support": args.min_support,
        "min_confidence": args.min_confidence,
        "min_lift": args.min_lift,
        "algoritmo_reglas": args.algoritmo_reglas,
        "factor_stock_seguridad": args.factor_stock_seguridad,
        "costo_retencion": args.costo_retencion,
        "margen_perdido": args.margen_perdido,
        "reportes_dir": args.reportes_dir,
        "models_dir": args.models_dir,
        "semilla": args.semilla,
        "publicar_modelos": False if args.sin_publicar else None,
        "generar_reportes": False if args.sin_reportes else None,
    }

    try:
        config = cargar_configuracion(
            overrides=overrides,
            config_json=args.config,
            env_file=env_file,
        )
    except ErrorConfiguracionPipeline as exc:
        print(f"Error de configuracion:\n{exc}", file=sys.stderr)
        return 2

    if args.solo_validar:
        print(json.dumps(config.resumen_seguro(), indent=2, ensure_ascii=False))
        return 0

    try:
        resultado = ejecutar_pipeline(config)
    except Exception as exc:  # noqa: BLE001
        print(f"Error durante la ejecucion del pipeline: {exc}", file=sys.stderr)
        return 1

    resumen = {
        "estado": "completado",
        "duracion_total_segundos": resultado.duracion_total_segundos,
        "etapas": [
            {
                "nombre": etapa.nombre,
                "estado": etapa.estado,
                "duracion_segundos": etapa.duracion_segundos,
                "detalle": etapa.detalle,
            }
            for etapa in resultado.etapas
        ],
    }
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
