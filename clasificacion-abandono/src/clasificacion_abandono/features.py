"""Extracción de variables predictivas y etiqueta de abandono sin fuga de futuro."""

from __future__ import annotations

from typing import Sequence

import numpy as np
import pandas as pd

COLUMNAS_FEATURES: tuple[str, ...] = (
    "recencia_dias",
    "frecuencia_total",
    "monto_total",
    "monto_promedio",
    "compras_ultimos_90d",
    "compras_90d_previos",
    "tendencia_90d",
    "categorias_distintas",
    "proporcion_promocion",
    "sucursales_distintas",
    "afiliado_lealtad",
    "antiguedad_dias",
)


def construir_dataset_corte(
    clientes: pd.DataFrame,
    ventas: pd.DataFrame,
    fecha_corte: str | pd.Timestamp,
    horizonte_dias: int = 60,
    detalle_venta: pd.DataFrame | None = None,
    productos: pd.DataFrame | None = None,
    incluir_etiqueta: bool = True,
) -> pd.DataFrame:
    """Construye el dataset de clientes para una fecha de corte sin mirar el futuro."""
    corte = pd.Timestamp(fecha_corte)
    inicio_90d = corte - pd.Timedelta(days=90)
    inicio_180d = corte - pd.Timedelta(days=180)
    fin_horizonte = corte + pd.Timedelta(days=horizonte_dias)

    cli = clientes.copy()
    cli["fecha_registro"] = pd.to_datetime(cli["fecha_registro"])
    cli = cli[cli["fecha_registro"] < corte].copy()

    ven = ventas.copy()
    ven["fecha"] = pd.to_datetime(ven["fecha"])
    ven["total"] = ven["total"].astype(float)
    ven = ven[ven["cliente_id"].notna()].copy()
    ven["cliente_id"] = ven["cliente_id"].astype(int)

    ven_pasado = ven[ven["fecha"] < corte].copy()
    if ven_pasado.empty or cli.empty:
        return pd.DataFrame(columns=["cliente_id", "fecha_corte", *COLUMNAS_FEATURES])

    # Solo clientes activos (con al menos una compra previa al corte)
    agg_base = (
        ven_pasado.groupby("cliente_id")
        .agg(
            ultima_compra=("fecha", "max"),
            frecuencia_total=("venta_id", "count"),
            monto_total=("total", "sum"),
            monto_promedio=("total", "mean"),
            sucursales_distintas=("sucursal_id", "nunique"),
        )
        .reset_index()
    )

    c_90 = (
        ven_pasado[ven_pasado["fecha"] >= inicio_90d]
        .groupby("cliente_id")["venta_id"]
        .count()
        .rename("compras_ultimos_90d")
    )
    c_prev = (
        ven_pasado[(ven_pasado["fecha"] >= inicio_180d) & (ven_pasado["fecha"] < inicio_90d)]
        .groupby("cliente_id")["venta_id"]
        .count()
        .rename("compras_90d_previos")
    )

    df = cli[["cliente_id", "afiliado_lealtad", "fecha_registro"]].merge(
        agg_base, on="cliente_id", how="inner"
    )
    df = df.merge(c_90, on="cliente_id", how="left").merge(c_prev, on="cliente_id", how="left")
    df["compras_ultimos_90d"] = df["compras_ultimos_90d"].fillna(0).astype(int)
    df["compras_90d_previos"] = df["compras_90d_previos"].fillna(0).astype(int)
    df["tendencia_90d"] = df["compras_ultimos_90d"] - df["compras_90d_previos"]
    df["recencia_dias"] = (corte - df["ultima_compra"]).dt.total_seconds() / 86400.0
    df["antiguedad_dias"] = (corte - df["fecha_registro"]).dt.total_seconds() / 86400.0
    df["afiliado_lealtad"] = df["afiliado_lealtad"].astype(int)

    if detalle_venta is not None and not detalle_venta.empty:
        det = detalle_venta.merge(
            ven_pasado[["venta_id", "cliente_id"]], on="venta_id", how="inner"
        )
        promo = (
            det.assign(con_desc=(det["descuento"].astype(float) > 0).astype(float))
            .groupby("cliente_id")["con_desc"]
            .mean()
            .rename("proporcion_promocion")
        )
        df = df.merge(promo, on="cliente_id", how="left")
        df["proporcion_promocion"] = df["proporcion_promocion"].fillna(0.0)

        if productos is not None and not productos.empty:
            det_prod = det.merge(productos[["producto_id", "categoria"]], on="producto_id", how="left")
            cats = (
                det_prod.groupby("cliente_id")["categoria"]
                .nunique()
                .rename("categorias_distintas")
            )
            df = df.merge(cats, on="cliente_id", how="left")
            df["categorias_distintas"] = df["categorias_distintas"].fillna(0).astype(int)
        else:
            df["categorias_distintas"] = 0
    else:
        df["proporcion_promocion"] = 0.0
        df["categorias_distintas"] = 0

    df["fecha_corte"] = corte.strftime("%Y-%m-%d")

    if incluir_etiqueta:
        ven_futuro = ven[(ven["fecha"] >= corte) & (ven["fecha"] < fin_horizonte)]
        activos_futuro = set(ven_futuro["cliente_id"].unique())
        df["abandono"] = (~df["cliente_id"].isin(activos_futuro)).astype(int)

    cols = ["cliente_id", "fecha_corte", *COLUMNAS_FEATURES]
    if incluir_etiqueta:
        cols.append("abandono")
    return df[cols].reset_index(drop=True)


def construir_datasets_temporales(
    clientes: pd.DataFrame,
    ventas: pd.DataFrame,
    fechas_corte_train: Sequence[str],
    fecha_corte_test: str,
    horizonte_dias: int = 60,
    detalle_venta: pd.DataFrame | None = None,
    productos: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Construye los conjuntos de entrenamiento (cortes históricos) y prueba (corte reciente)."""
    partes_train = [
        construir_dataset_corte(
            clientes=clientes,
            ventas=ventas,
            fecha_corte=fc,
            horizonte_dias=horizonte_dias,
            detalle_venta=detalle_venta,
            productos=productos,
            incluir_etiqueta=True,
        )
        for fc in fechas_corte_train
    ]
    df_train = pd.concat(partes_train, ignore_index=True) if partes_train else pd.DataFrame()
    df_test = construir_dataset_corte(
        clientes=clientes,
        ventas=ventas,
        fecha_corte=fecha_corte_test,
        horizonte_dias=horizonte_dias,
        detalle_venta=detalle_venta,
        productos=productos,
        incluir_etiqueta=True,
    )
    return df_train, df_test
