#!/usr/bin/env python3
"""Ejecuta el pipeline parametrizado con papermill y genera el reporte en notebook y HTML."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = BASE_DIR / "pipeline_simplificado.ipynb"
DEFAULT_OUTPUT_DIR = BASE_DIR / "reportes"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ejecuta el pipeline de análisis de quiebres y pronóstico con un solo comando."
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="Notebook fuente.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Carpeta de salida.")
    parser.add_argument("--nombre", default="reporte_pipeline", help="Nombre base de los archivos de salida.")
    parser.add_argument("--db-url", default="", help="Cadena de conexión PostgreSQL (por defecto usa DATABASE_URL).")
    parser.add_argument("--fecha-inicio", default="", help="Fecha inicial YYYY-MM-DD (opcional).")
    parser.add_argument("--fecha-corte", default="", help="Fecha de corte YYYY-MM-DD (opcional).")
    parser.add_argument("--horizonte", type=int, default=4, help="Semanas a pronosticar (por defecto 4).")
    parser.add_argument(
        "--modelo",
        default="auto",
        choices=["auto", "ridge", "poisson", "random_forest", "gradient_boosting"],
        help="Modelo para el pronóstico final.",
    )
    parser.add_argument(
        "--stock-seguridad",
        type=float,
        default=0.25,
        help="Fracción de demanda de 4 semanas como stock de seguridad (por defecto 0.25).",
    )
    parser.add_argument(
        "--sin-html",
        action="store_true",
        help="Omite la exportación a HTML y deja solo el notebook ejecutado.",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv(BASE_DIR / ".env")
    args = parse_args()

    db_url = args.db_url.strip() or os.getenv("DATABASE_URL", "").strip()
    if not db_url:
        print("Error: proporciona --db-url o define DATABASE_URL en .env / entorno.", file=sys.stderr)
        return 1

    args.output_dir.mkdir(parents=True, exist_ok=True)
    out_ipynb = args.output_dir / f"{args.nombre}.ipynb"

    env = os.environ.copy()
    env["DATABASE_URL"] = db_url

    cmd_papermill = [
        sys.executable,
        "-m",
        "papermill",
        str(args.input),
        str(out_ipynb),
        "-p", "FECHA_INICIO", args.fecha_inicio,
        "-p", "FECHA_CORTE", args.fecha_corte,
        "-p", "HORIZONTE_SEMANAS", str(args.horizonte),
        "-p", "MODELO_PRONOSTICO", args.modelo,
        "-p", "FACTOR_STOCK_SEGURIDAD", str(args.stock_seguridad),
    ]

    print(f"Ejecutando pipeline -> {out_ipynb}")
    res = subprocess.run(cmd_papermill, env=env)
    if res.returncode != 0:
        return res.returncode

    if not args.sin_html:
        cmd_html = [
            sys.executable,
            "-m",
            "nbconvert",
            "--to", "html",
            "--no-input",
            str(out_ipynb),
            "--output-dir", str(args.output_dir),
        ]
        print(f"Exportando reporte HTML -> {args.output_dir / f'{args.nombre}.html'}")
        res_html = subprocess.run(cmd_html, env=env)
        if res_html.returncode != 0:
            return res_html.returncode

    print("Pipeline completado correctamente.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
