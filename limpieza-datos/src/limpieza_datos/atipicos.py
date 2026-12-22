"""Deteccion y gestion de valores atipicos por reglas de negocio y metodos estadisticos."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping

import numpy as np
import pandas as pd

from limpieza_datos._utilidades import descartar_filas
from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza


@dataclass(slots=True)
class ResumenAtipicosTabla:
    """Metricas de valores atipicos detectados y gestionados en una tabla."""

    atipicos_detectados_por_columna: dict[str, int] = field(default_factory=dict)
    atipicos_acotados_o_corregidos: int = 0
    filas_eliminadas: int = 0
    reglas_aplicadas: list[str] = field(default_factory=list)

    @property
    def atipicos_detectados_total(self) -> int:
        return sum(self.atipicos_detectados_por_columna.values())

    @property
    def atipicos_gestionados_total(self) -> int:
        return self.atipicos_acotados_o_corregidos + self.filas_eliminadas


def _registrar(resumen: ResumenAtipicosTabla, columna: str, cantidad: int, regla: str) -> None:
    if cantidad <= 0:
        return
    resumen.atipicos_detectados_por_columna[columna] = (
        resumen.atipicos_detectados_por_columna.get(columna, 0) + int(cantidad)
    )
    if regla not in resumen.reglas_aplicadas:
        resumen.reglas_aplicadas.append(regla)


def _eliminar_atipicos(
    df: pd.DataFrame,
    columna: str,
    mascara: pd.Series,
    regla: str,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if not mascara.any():
        return df
    df, n = descartar_filas(df, mascara, regla, descartados)
    _registrar(resumen, columna, n, regla)
    resumen.filas_eliminadas += n
    return df


def _calcular_limite_superior_robusto(
    serie: pd.Series,
    cfg: ConfiguracionLimpieza,
    piso_minimo: float = 0.0,
) -> float | None:
    """Calcula un limite superior combinando Tukey extremo (IQR) y puntaje Z modificado (MAD)."""
    valores = pd.to_numeric(serie, errors="coerce").dropna()
    if len(valores) < cfg.min_muestras_estadistica:
        return None

    q1, q3 = float(valores.quantile(0.25)), float(valores.quantile(0.75))
    iqr = q3 - q1
    mediana = float(valores.median())
    mad = float(np.median(np.abs(valores.to_numpy(dtype=float) - mediana)))

    if iqr > 0 and mad > 0:
        return max(q3 + cfg.factor_iqr * iqr, mediana + (cfg.umbral_z_mad * mad) / 0.6745, piso_minimo)
    if iqr > 0:
        return max(q3 + cfg.factor_iqr * iqr, piso_minimo)
    if mediana > 0:
        return max(mediana * cfg.factor_extremo_serie_constante, piso_minimo)
    return None


def _gestionar_atipicos(
    df: pd.DataFrame,
    columna: str,
    mascara: pd.Series,
    reemplazo: pd.Series | float,
    regla: str,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
    entero: bool = False,
) -> pd.DataFrame:
    if not mascara.any():
        return df
    if cfg.estrategia_atipicos == "eliminar":
        return _eliminar_atipicos(df, columna, mascara, regla, resumen, descartados)

    cant = int(mascara.sum())
    _registrar(resumen, columna, cant, regla)
    nuevos = reemplazo.loc[mascara] if isinstance(reemplazo, pd.Series) else reemplazo
    df.loc[mascara, columna] = np.floor(nuevos) if entero else nuevos
    resumen.atipicos_acotados_o_corregidos += cant
    return df


def _gestionar_extremos_por_grupo(
    df: pd.DataFrame,
    columna_grupo: str,
    columna_valor: str,
    piso_minimo: float,
    regla: str,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if columna_grupo not in df.columns or columna_valor not in df.columns:
        return df
    mask_total = pd.Series(False, index=df.index)
    topes = pd.Series(np.nan, index=df.index, dtype=float)
    for _, grupo in df.groupby(columna_grupo):
        limite = _calcular_limite_superior_robusto(grupo[columna_valor], cfg, piso_minimo=piso_minimo)
        if limite is None:
            continue
        vals = pd.to_numeric(grupo[columna_valor], errors="coerce")
        ext = vals > limite
        if ext.any():
            mask_total.loc[grupo.index[ext]] = True
            topes.loc[grupo.index[ext]] = math.floor(limite)
    return _gestionar_atipicos(
        df, columna_valor, mask_total, topes, regla, cfg, resumen, descartados, entero=True
    )


def _tratar_producto(
    df: pd.DataFrame, cfg: ConfiguracionLimpieza, resumen: ResumenAtipicosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "precio_venta" in df.columns:
        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        validos = precios[precios > 0]
        if (precios <= 0).any():
            if not validos.empty and cfg.estrategia_atipicos == "acotar":
                df = _gestionar_atipicos(
                    df,
                    "precio_venta",
                    precios <= 0,
                    round(float(validos.median()), 2),
                    "precio_venta_no_positivo",
                    cfg,
                    resumen,
                    descartados,
                )
            else:
                df = _eliminar_atipicos(df, "precio_venta", precios <= 0, "precio_venta_no_positivo", resumen, descartados)

        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        cfg_ext = ConfiguracionLimpieza(
            factor_iqr=cfg.factor_iqr * 3.0,
            umbral_z_mad=cfg.umbral_z_mad * 2.5,
            min_muestras_estadistica=cfg.min_muestras_estadistica,
        )
        limite_ext = _calcular_limite_superior_robusto(precios, cfg_ext, piso_minimo=1000.0)
        if limite_ext is not None and (precios > limite_ext).any():
            mask_ext = precios > limite_ext
            df = _gestionar_atipicos(
                df,
                "precio_venta",
                mask_ext,
                round(float(precios[~mask_ext].median()), 2),
                "precio_venta_atipico_extremo",
                cfg,
                resumen,
                descartados,
            )

    if {"costo", "precio_venta"}.issubset(df.columns):
        costos = pd.to_numeric(df["costo"], errors="coerce")
        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        validos_r = (costos > 0) & (precios > 0) & (costos <= precios * cfg.max_ratio_costo_precio)
        ratio_med = float((costos[validos_r] / precios[validos_r]).median()) if validos_r.any() else 0.5
        inv_costo = (costos <= 0) | (costos > precios * cfg.max_ratio_costo_precio)
        df = _gestionar_atipicos(
            df,
            "costo",
            inv_costo,
            (precios * ratio_med).round(2).clip(lower=0.01),
            "costo_inconsistente_con_precio_venta",
            cfg,
            resumen,
            descartados,
        )
    return df


def _tratar_detalle_venta(
    df: pd.DataFrame,
    producto_df: pd.DataFrame | None,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "cantidad" in df.columns:
        cant = pd.to_numeric(df["cantidad"], errors="coerce")
        df = _eliminar_atipicos(df, "cantidad", cant <= 0, "cantidad_no_positiva", resumen, descartados)
        cant = pd.to_numeric(df["cantidad"], errors="coerce")
        lim_stat = _calcular_limite_superior_robusto(cant, cfg, piso_minimo=30.0)
        lim_sup = min(float(cfg.max_cantidad_venta), lim_stat) if lim_stat is not None else float(cfg.max_cantidad_venta)
        df = _gestionar_atipicos(
            df, "cantidad", cant > lim_sup, int(math.floor(lim_sup)), "cantidad_venta_atipica", cfg, resumen, descartados, entero=True
        )

    if "precio_unitario" in df.columns:
        precios_u = pd.to_numeric(df["precio_unitario"], errors="coerce")
        mapa_cat: dict[int, float] = {}
        if producto_df is not None and {"producto_id", "precio_venta"}.issubset(producto_df.columns):
            cat_ok = producto_df[["producto_id", "precio_venta"]].dropna()
            mapa_cat = {int(p): float(v) for p, v in zip(cat_ok["producto_id"], cat_ok["precio_venta"]) if float(v) > 0}

        if mapa_cat and "producto_id" in df.columns:
            p_cat = df["producto_id"].map(lambda p: mapa_cat.get(int(p), np.nan) if not pd.isna(p) else np.nan)
            fuera = (precios_u <= 0) | (
                p_cat.notna()
                & ((precios_u < p_cat * cfg.min_ratio_precio_catalogo) | (precios_u > p_cat * cfg.max_ratio_precio_catalogo))
            )
            df = _gestionar_atipicos(
                df,
                "precio_unitario",
                fuera & p_cat.notna(),
                p_cat.round(2),
                "precio_unitario_fuera_de_rango_catalogo",
                cfg,
                resumen,
                descartados,
            )
            precios_u = pd.to_numeric(df["precio_unitario"], errors="coerce")
            p_cat = df["producto_id"].map(lambda p: mapa_cat.get(int(p), np.nan) if not pd.isna(p) else np.nan)
            df = _eliminar_atipicos(
                df, "precio_unitario", (precios_u <= 0) & p_cat.isna(), "precio_unitario_no_positivo", resumen, descartados
            )
        else:
            df = _eliminar_atipicos(df, "precio_unitario", precios_u <= 0, "precio_unitario_no_positivo", resumen, descartados)

    if "descuento" in df.columns:
        desc = pd.to_numeric(df["descuento"], errors="coerce")
        df = _gestionar_atipicos(df, "descuento", desc < 0, 0.0, "descuento_negativo", cfg, resumen, descartados)
        desc = pd.to_numeric(df["descuento"], errors="coerce")
        df = _gestionar_atipicos(df, "descuento", desc > 100, 0.0, "descuento_mayor_a_100", cfg, resumen, descartados)
    return df


def _tratar_abastecimiento(
    df: pd.DataFrame, cfg: ConfiguracionLimpieza, resumen: ResumenAtipicosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "cantidad_pedida" in df.columns:
        ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
        df = _eliminar_atipicos(df, "cantidad_pedida", ped <= 0, "cantidad_pedida_no_positiva", resumen, descartados)
        ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
        limite = _calcular_limite_superior_robusto(ped, cfg, piso_minimo=500.0)
        if limite is not None:
            df = _gestionar_atipicos(
                df, "cantidad_pedida", ped > limite, int(math.floor(limite)), "cantidad_pedida_atipica", cfg, resumen, descartados, entero=True
            )

    if "cantidad_entregada" in df.columns:
        ent = pd.to_numeric(df["cantidad_entregada"], errors="coerce")
        df = _gestionar_atipicos(
            df, "cantidad_entregada", ent < 0, 0, "cantidad_entregada_negativa", cfg, resumen, descartados, entero=True
        )
        if "cantidad_pedida" in df.columns:
            ent = pd.to_numeric(df["cantidad_entregada"], errors="coerce")
            ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
            df = _gestionar_atipicos(
                df,
                "cantidad_entregada",
                ent > ped * 2.0,
                ped,
                "cantidad_entregada_excede_pedido",
                cfg,
                resumen,
                descartados,
                entero=True,
            )
    return df


def detectar_y_tratar_atipicos(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, ResumenAtipicosTabla], dict[str, pd.DataFrame]]:
    """Detecta y trata valores atipicos mediante reglas explicitas de negocio y estadistica robusta."""
    cfg = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenAtipicosTabla] = {nombre: ResumenAtipicosTabla() for nombre in trabajo}
    descartados_totales: dict[str, pd.DataFrame] = {}

    secuencia = (
        "producto",
        "detalle_venta",
        "venta",
        "inventario",
        "abastecimiento",
        "promocion",
        "reporte_epidemiologico",
    )
    for nombre in secuencia:
        if nombre not in trabajo or trabajo[nombre].empty:
            continue
        df = trabajo[nombre]
        resumen = resumenes[nombre]
        lista_desc: list[pd.DataFrame] = []

        if nombre == "producto":
            df = _tratar_producto(df, cfg, resumen, lista_desc)
        elif nombre == "detalle_venta":
            df = _tratar_detalle_venta(df, trabajo.get("producto"), cfg, resumen, lista_desc)
        elif nombre == "venta" and "total" in df.columns:
            tot = pd.to_numeric(df["total"], errors="coerce")
            df = _gestionar_atipicos(df, "total", tot < 0, 0.0, "total_venta_negativo", cfg, resumen, lista_desc)
        elif nombre == "inventario" and "existencias" in df.columns:
            ex = pd.to_numeric(df["existencias"], errors="coerce")
            df = _gestionar_atipicos(df, "existencias", ex < 0, 0, "existencias_negativas", cfg, resumen, lista_desc, entero=True)
            df = _gestionar_extremos_por_grupo(
                df, "producto_id", "existencias", 200.0, "existencias_atipicas_estadisticas", cfg, resumen, lista_desc
            )
        elif nombre == "abastecimiento":
            df = _tratar_abastecimiento(df, cfg, resumen, lista_desc)
        elif nombre == "promocion" and "descuento_pct" in df.columns:
            desc = pd.to_numeric(df["descuento_pct"], errors="coerce")
            df = _eliminar_atipicos(
                df, "descuento_pct", (desc <= 0) | (desc >= 100), "descuento_promocion_fuera_de_rango", resumen, lista_desc
            )
        elif nombre == "reporte_epidemiologico" and "casos_ira" in df.columns:
            casos = pd.to_numeric(df["casos_ira"], errors="coerce")
            df = _gestionar_atipicos(df, "casos_ira", casos < 0, 0, "casos_ira_negativos", cfg, resumen, lista_desc, entero=True)
            df = _gestionar_extremos_por_grupo(
                df, "region", "casos_ira", 2000.0, "casos_ira_atipicos_estadisticos", cfg, resumen, lista_desc
            )

        trabajo[nombre] = df.reset_index(drop=True)
        if lista_desc:
            descartados_totales[nombre] = pd.concat(lista_desc, ignore_index=True)

    return trabajo, resumenes, descartados_totales
