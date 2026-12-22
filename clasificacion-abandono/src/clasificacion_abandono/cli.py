"""CLI parametrizable para entrenar y exportar el modelo de abandono (Módulo 11)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import pandas as pd
import psycopg

from clasificacion_abandono.entrenamiento import ejecutar_entrenamiento
from clasificacion_abandono.features import construir_datasets_temporales


def cargar_tablas_postgres(dsn: str, esquema: str = "farmacia") -> dict[str, pd.DataFrame]:
    """Carga las tablas necesarias desde PostgreSQL en modo solo lectura."""
    tablas = ("cliente", "venta", "detalle_venta", "producto")
    datos: dict[str, pd.DataFrame] = {}
    with psycopg.connect(dsn) as conn:
        for tabla in tablas:
            query = f"SELECT * FROM {esquema}.{tabla}"
            with conn.cursor() as cur:
                cur.execute(query)
                cols = [desc.name for desc in cur.description]
                rows = cur.fetchall()
            datos[tabla] = pd.DataFrame(rows, columns=cols)
    return datos


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Entrena y exporta a ONNX el clasificador de riesgo de abandono."
    )
    parser.add_argument(
        "--db-url",
        default=os.environ.get("DB_URL") or os.environ.get("DATABASE_URL") or "",
        help="DSN de PostgreSQL (o usar variable de entorno DB_URL / DATABASE_URL).",
    )
    parser.add_argument("--esquema", default="farmacia", help="Esquema de PostgreSQL.")
    parser.add_argument(
        "--fechas-train",
        nargs="+",
        required=True,
        help="Fechas de corte históricas para entrenamiento (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--fecha-test",
        required=True,
        help="Fecha de corte más reciente con etiqueta conocida (YYYY-MM-DD).",
    )
    parser.add_argument("--horizonte-dias", type=int, default=60)
    parser.add_argument(
        "--clasificador",
        default="bosque_aleatorio",
        choices=("regresion_logistica", "arbol_decision", "bosque_aleatorio"),
    )
    parser.add_argument("--umbral", type=float, default=None)
    parser.add_argument("--costo-retencion", type=float, default=25.0)
    parser.add_argument("--margen-perdido", type=float, default=150.0)
    parser.add_argument("--salida", type=Path, default=Path("models/abandono"))
    args = parser.parse_args()

    if not args.db_url:
        raise SystemExit("Error: debe proporcionar --db-url o definir DB_URL / DATABASE_URL.")

    tablas = cargar_tablas_postgres(args.db_url, esquema=args.esquema)
    df_train, df_test = construir_datasets_temporales(
        clientes=tablas["cliente"],
        ventas=tablas["venta"],
        fechas_corte_train=args.fechas_train,
        fecha_corte_test=args.fecha_test,
        horizonte_dias=args.horizonte_dias,
        detalle_venta=tablas["detalle_venta"],
        productos=tablas["producto"],
    )

    resumen = ejecutar_entrenamiento(
        df_train=df_train,
        df_test=df_test,
        clasificador_elegido=args.clasificador,
        umbral_manual=args.umbral,
        costo_retencion=args.costo_retencion,
        margen_perdido=args.margen_perdido,
        directorio_salida=args.salida,
    )
    print(json.dumps(resumen, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
