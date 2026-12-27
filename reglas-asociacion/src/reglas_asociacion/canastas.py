"""Construcción de canastas transaccionales y justificación cuantitativa del nivel."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

import pandas as pd

NivelAgrupacion = Literal["producto", "principio_activo", "categoria"]
NIVELES_VALIDOS: tuple[NivelAgrupacion, ...] = ("producto", "principio_activo", "categoria")


@dataclass(frozen=True, slots=True)
class ResultadoCanastas:
    """Matriz booleana venta × ítem lista para Apriori / FP-Growth."""

    matriz: pd.DataFrame
    nivel: NivelAgrupacion
    total_transacciones: int
    transacciones_multilinea: int
    tamano_promedio: float
    distribucion_tamanos: dict[int, int]
    items_unicos: int


def construir_canastas(
    venta: pd.DataFrame,
    detalle_venta: pd.DataFrame,
    producto: pd.DataFrame,
    nivel: NivelAgrupacion = "producto",
) -> ResultadoCanastas:
    """Transforma ventas y su detalle en una matriz booleana una fila por venta_id."""
    if nivel not in NIVELES_VALIDOS:
        raise ValueError(f"Nivel de agrupación inválido: {nivel!r}. Use uno de {NIVELES_VALIDOS}.")

    ids_ventas = set(venta["venta_id"].astype("int64").tolist())
    if not ids_ventas:
        return ResultadoCanastas(
            matriz=pd.DataFrame(dtype=bool),
            nivel=nivel,
            total_transacciones=0,
            transacciones_multilinea=0,
            tamano_promedio=0.0,
            distribucion_tamanos={},
            items_unicos=0,
        )

    detalle = detalle_venta[detalle_venta["venta_id"].isin(ids_ventas)].copy()
    detalle = detalle[detalle["producto_id"].isin(set(producto["producto_id"].tolist()))].copy()

    if detalle.empty:
        return ResultadoCanastas(
            matriz=pd.DataFrame(index=sorted(ids_ventas), dtype=bool),
            nivel=nivel,
            total_transacciones=0,
            transacciones_multilinea=0,
            tamano_promedio=0.0,
            distribucion_tamanos={},
            items_unicos=0,
        )

    if nivel == "producto":
        columna_item = "producto_id"
        pares = detalle[["venta_id", columna_item]].drop_duplicates()
        pares["presente"] = True
        matriz = pares.pivot(index="venta_id", columns=columna_item, values="presente").notna()
    else:
        mapa = producto.set_index("producto_id")[nivel].astype(str).str.strip().str.lower()
        detalle["item_nivel"] = detalle["producto_id"].map(mapa).fillna("")
        detalle = detalle[detalle["item_nivel"] != ""].copy()
        pares = detalle[["venta_id", "item_nivel"]].drop_duplicates()
        pares["presente"] = True
        matriz = pares.pivot(index="venta_id", columns="item_nivel", values="presente").notna()

    tamanos = matriz.sum(axis=1).astype(int)
    distribucion = {
        int(k): int(v) for k, v in tamanos.value_counts().sort_index().items()
    }
    total_tx = int(len(matriz))
    multilinea = int((tamanos >= 2).sum())

    return ResultadoCanastas(
        matriz=matriz,
        nivel=nivel,
        total_transacciones=total_tx,
        transacciones_multilinea=multilinea,
        tamano_promedio=round(float(tamanos.mean()), 4) if total_tx else 0.0,
        distribucion_tamanos=distribucion,
        items_unicos=int(matriz.shape[1]),
    )


def resumir_comparacion_niveles(
    venta: pd.DataFrame,
    detalle_venta: pd.DataFrame,
    producto: pd.DataFrame,
) -> dict[str, Any]:
    """Documenta el efecto de agrupar por producto vs principio activo vs categoría."""
    resumen: dict[str, Any] = {}
    for nivel in NIVELES_VALIDOS:
        res = construir_canastas(venta, detalle_venta, producto, nivel=nivel)
        detalle_nivel: dict[str, Any] = {
            "total_transacciones": res.total_transacciones,
            "transacciones_multilinea": res.transacciones_multilinea,
            "pct_multilinea": round(
                res.transacciones_multilinea / res.total_transacciones * 100.0, 2
            )
            if res.total_transacciones
            else 0.0,
            "items_unicos": res.items_unicos,
            "tamano_promedio": res.tamano_promedio,
        }
        if nivel == "principio_activo" and "no aplica" in res.matriz.columns:
            detalle_nivel["alerta_agrupacion"] = (
                "Varios productos no farmacológicos comparten principio_activo='no aplica' "
                "y se colapsan en un solo ítem artificial."
            )
        elif nivel == "categoria":
            detalle_nivel["alerta_agrupacion"] = (
                "Agrupar por categoría oculta co-ocurrencias dentro de la misma categoría "
                "(p. ej. gastrointestinal o vitaminas) y pierde trazabilidad de receta/stock."
            )
        else:
            detalle_nivel["justificacion_elegida"] = (
                "Preserva trazabilidad exacta por SKU para validar requiere_receta, "
                "existencias en sucursales abiertas, margen de contribución y contrato de marketing-mcp."
            )
        resumen[nivel] = detalle_nivel
    return resumen
