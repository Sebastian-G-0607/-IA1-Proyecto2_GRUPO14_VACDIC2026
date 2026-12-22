"""Deteccion y gestion de valores atipicos por reglas de negocio y metodos estadisticos."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import numpy as np
import pandas as pd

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


def _calcular_limite_superior_robusto(
    serie: pd.Series,
    cfg: ConfiguracionLimpieza,
    piso_minimo: float = 0.0,
) -> float | None:
    """Calcula un limite superior combinando Tukey extremo (IQR) y puntaje Z modificado (MAD)."""
    valores = pd.to_numeric(serie, errors="coerce").dropna()
    if len(valores) < cfg.min_muestras_estadistica:
        return None

    q1 = float(valores.quantile(0.25))
    q3 = float(valores.quantile(0.75))
    iqr = q3 - q1
    mediana = float(valores.median())
    mad = float(np.median(np.abs(valores.to_numpy(dtype=float) - mediana)))

    if iqr > 0 and mad > 0:
        limite_iqr = q3 + cfg.factor_iqr * iqr
        limite_mad = mediana + (cfg.umbral_z_mad * mad) / 0.6745
        limite = max(limite_iqr, limite_mad, piso_minimo)
        return limite

    if iqr > 0:
        return max(q3 + cfg.factor_iqr * iqr, piso_minimo)

    if mediana > 0:
        return max(mediana * cfg.factor_extremo_serie_constante, piso_minimo)

    return None


def _gestionar_limite_superior(
    df: pd.DataFrame,
    columna: str,
    mascara_atipicos: pd.Series,
    limite_acote: pd.Series | float,
    regla: str,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
    entero: bool = False,
) -> pd.DataFrame:
    if not mascara_atipicos.any():
        return df

    cant = int(mascara_atipicos.sum())
    _registrar(resumen, columna, cant, regla)

    if cfg.estrategia_atipicos == "eliminar":
        eliminadas = df.loc[mascara_atipicos].copy()
        eliminadas["_motivo_descarte"] = regla
        descartados.append(eliminadas)
        resumen.filas_eliminadas += cant
        return df.loc[~mascara_atipicos].copy()

    if isinstance(limite_acote, pd.Series):
        nuevos = limite_acote.loc[mascara_atipicos]
    else:
        nuevos = limite_acote
    if entero:
        nuevos = np.round(nuevos)
    df.loc[mascara_atipicos, columna] = nuevos
    resumen.atipicos_acotados_o_corregidos += cant
    return df


def _tratar_atipicos_producto(
    df: pd.DataFrame,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty:
        return df

    if "precio_venta" in df.columns:
        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        inv_precio = precios <= 0
        if inv_precio.any():
            validos = precios[precios > 0]
            if not validos.empty and cfg.estrategia_atipicos == "acotar":
                mediana = round(float(validos.median()), 2)
                df.loc[inv_precio, "precio_venta"] = mediana
                _registrar(resumen, "precio_venta", int(inv_precio.sum()), "precio_venta_no_positivo")
                resumen.atipicos_acotados_o_corregidos += int(inv_precio.sum())
            else:
                _registrar(resumen, "precio_venta", int(inv_precio.sum()), "precio_venta_no_positivo")
                eliminadas = df.loc[inv_precio].copy()
                eliminadas["_motivo_descarte"] = "precio_venta_no_positivo"
                descartados.append(eliminadas)
                resumen.filas_eliminadas += int(inv_precio.sum())
                df = df.loc[~inv_precio].copy()

        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        limite_extremo = _calcular_limite_superior_robusto(
            precios,
            ConfiguracionLimpieza(
                factor_iqr=cfg.factor_iqr * 3.0,
                umbral_z_mad=cfg.umbral_z_mad * 2.5,
                min_muestras_estadistica=cfg.min_muestras_estadistica,
            ),
            piso_minimo=1000.0,
        )
        if limite_extremo is not None:
            mask_ext = precios > limite_extremo
            if mask_ext.any():
                mediana_precio = round(float(precios[~mask_ext].median()), 2)
                df = _gestionar_limite_superior(
                    df,
                    "precio_venta",
                    mask_ext,
                    mediana_precio,
                    "precio_venta_atipico_extremo",
                    cfg,
                    resumen,
                    descartados,
                    entero=False,
                )

    if "costo" in df.columns and "precio_venta" in df.columns:
        costos = pd.to_numeric(df["costo"], errors="coerce")
        precios = pd.to_numeric(df["precio_venta"], errors="coerce")
        validos_ratio = (costos > 0) & (precios > 0) & (costos <= precios * cfg.max_ratio_costo_precio)
        ratio_med = (
            float((costos[validos_ratio] / precios[validos_ratio]).median())
            if validos_ratio.any()
            else 0.5
        )

        inv_costo = (costos <= 0) | (costos > precios * cfg.max_ratio_costo_precio)
        if inv_costo.any():
            reemplazo = (precios * ratio_med).round(2).clip(lower=0.01)
            df = _gestionar_limite_superior(
                df,
                "costo",
                inv_costo,
                reemplazo,
                "costo_inconsistente_con_precio_venta",
                cfg,
                resumen,
                descartados,
                entero=False,
            )

    return df


def _tratar_atipicos_detalle_venta(
    df: pd.DataFrame,
    producto_df: pd.DataFrame | None,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty:
        return df

    if "cantidad" in df.columns:
        cant = pd.to_numeric(df["cantidad"], errors="coerce")
        no_pos = cant <= 0
        if no_pos.any():
            n = int(no_pos.sum())
            _registrar(resumen, "cantidad", n, "cantidad_no_positiva")
            eliminadas = df.loc[no_pos].copy()
            eliminadas["_motivo_descarte"] = "cantidad_no_positiva"
            descartados.append(eliminadas)
            resumen.filas_eliminadas += n
            df = df.loc[~no_pos].copy()

        cant = pd.to_numeric(df["cantidad"], errors="coerce")
        limite_stat = _calcular_limite_superior_robusto(cant, cfg, piso_minimo=10.0)
        limite_sup = (
            min(float(cfg.max_cantidad_venta), limite_stat)
            if limite_stat is not None
            else float(cfg.max_cantidad_venta)
        )
        mask_alta = cant > limite_sup
        df = _gestionar_limite_superior(
            df,
            "cantidad",
            mask_alta,
            int(round(limite_sup)),
            "cantidad_venta_atipica",
            cfg,
            resumen,
            descartados,
            entero=True,
        )

    if "precio_unitario" in df.columns:
        precios_u = pd.to_numeric(df["precio_unitario"], errors="coerce")
        mapa_catalogo: dict[int, float] = {}
        if producto_df is not None and {"producto_id", "precio_venta"}.issubset(producto_df.columns):
            cat_valid = producto_df[["producto_id", "precio_venta"]].dropna()
            mapa_catalogo = {
                int(pid): float(pv)
                for pid, pv in zip(cat_valid["producto_id"], cat_valid["precio_venta"])
                if float(pv) > 0
            }

        if mapa_catalogo and "producto_id" in df.columns:
            precio_cat = df["producto_id"].map(
                lambda pid: mapa_catalogo.get(int(pid), np.nan) if not pd.isna(pid) else np.nan
            )
            fuera_rango = (precios_u <= 0) | (
                precio_cat.notna()
                & (
                    (precios_u < precio_cat * cfg.min_ratio_precio_catalogo)
                    | (precios_u > precio_cat * cfg.max_ratio_precio_catalogo)
                )
            )
            if fuera_rango.any():
                con_cat = fuera_rango & precio_cat.notna()
                sin_cat = fuera_rango & precio_cat.isna()
                if con_cat.any():
                    df = _gestionar_limite_superior(
                        df,
                        "precio_unitario",
                        con_cat,
                        precio_cat.round(2),
                        "precio_unitario_fuera_de_rango_catalogo",
                        cfg,
                        resumen,
                        descartados,
                        entero=False,
                    )
                if sin_cat.any():
                    n = int(sin_cat.sum())
                    _registrar(resumen, "precio_unitario", n, "precio_unitario_no_positivo")
                    eliminadas = df.loc[sin_cat].copy()
                    eliminadas["_motivo_descarte"] = "precio_unitario_no_positivo"
                    descartados.append(eliminadas)
                    resumen.filas_eliminadas += n
                    df = df.loc[~sin_cat].copy()
        else:
            no_pos = precios_u <= 0
            if no_pos.any():
                n = int(no_pos.sum())
                _registrar(resumen, "precio_unitario", n, "precio_unitario_no_positivo")
                eliminadas = df.loc[no_pos].copy()
                eliminadas["_motivo_descarte"] = "precio_unitario_no_positivo"
                descartados.append(eliminadas)
                resumen.filas_eliminadas += n
                df = df.loc[~no_pos].copy()

    if "descuento" in df.columns:
        desc = pd.to_numeric(df["descuento"], errors="coerce")
        neg = desc < 0
        if neg.any():
            df = _gestionar_limite_superior(
                df,
                "descuento",
                neg,
                0.0,
                "descuento_negativo",
                cfg,
                resumen,
                descartados,
                entero=False,
            )
        desc = pd.to_numeric(df["descuento"], errors="coerce")
        mayor_100 = desc > 100
        if mayor_100.any():
            df = _gestionar_limite_superior(
                df,
                "descuento",
                mayor_100,
                0.0,
                "descuento_mayor_a_100",
                cfg,
                resumen,
                descartados,
                entero=False,
            )

    return df


def _tratar_atipicos_venta(
    df: pd.DataFrame,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty or "total" not in df.columns:
        return df
    totales = pd.to_numeric(df["total"], errors="coerce")
    neg = totales < 0
    if neg.any():
        df = _gestionar_limite_superior(
            df,
            "total",
            neg,
            0.0,
            "total_venta_negativo",
            cfg,
            resumen,
            descartados,
            entero=False,
        )
    return df


def _tratar_atipicos_inventario(
    df: pd.DataFrame,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty or "existencias" not in df.columns:
        return df

    ex = pd.to_numeric(df["existencias"], errors="coerce")
    neg = ex < 0
    if neg.any():
        df = _gestionar_limite_superior(
            df,
            "existencias",
            neg,
            0,
            "existencias_negativas",
            cfg,
            resumen,
            descartados,
            entero=True,
        )

    ex = pd.to_numeric(df["existencias"], errors="coerce")
    if "producto_id" in df.columns:
        mask_total = pd.Series(False, index=df.index)
        topes = pd.Series(np.nan, index=df.index, dtype=float)
        for _, grupo in df.groupby("producto_id"):
            limite = _calcular_limite_superior_robusto(
                grupo["existencias"], cfg, piso_minimo=200.0
            )
            if limite is None:
                continue
            vals = pd.to_numeric(grupo["existencias"], errors="coerce")
            ext = vals > limite
            if ext.any():
                mask_total.loc[grupo.index[ext]] = True
                topes.loc[grupo.index[ext]] = round(limite)
        if mask_total.any():
            df = _gestionar_limite_superior(
                df,
                "existencias",
                mask_total,
                topes,
                "existencias_atipicas_estadisticas",
                cfg,
                resumen,
                descartados,
                entero=True,
            )
    return df


def _tratar_atipicos_abastecimiento(
    df: pd.DataFrame,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty:
        return df

    if "cantidad_pedida" in df.columns:
        ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
        no_pos = ped <= 0
        if no_pos.any():
            n = int(no_pos.sum())
            _registrar(resumen, "cantidad_pedida", n, "cantidad_pedida_no_positiva")
            eliminadas = df.loc[no_pos].copy()
            eliminadas["_motivo_descarte"] = "cantidad_pedida_no_positiva"
            descartados.append(eliminadas)
            resumen.filas_eliminadas += n
            df = df.loc[~no_pos].copy()

        ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
        limite = _calcular_limite_superior_robusto(ped, cfg, piso_minimo=500.0)
        if limite is not None:
            mask_ext = ped > limite
            df = _gestionar_limite_superior(
                df,
                "cantidad_pedida",
                mask_ext,
                int(round(limite)),
                "cantidad_pedida_atipica",
                cfg,
                resumen,
                descartados,
                entero=True,
            )

    if "cantidad_entregada" in df.columns:
        ent = pd.to_numeric(df["cantidad_entregada"], errors="coerce")
        neg = ent < 0
        if neg.any():
            df = _gestionar_limite_superior(
                df,
                "cantidad_entregada",
                neg,
                0,
                "cantidad_entregada_negativa",
                cfg,
                resumen,
                descartados,
                entero=True,
            )
        if "cantidad_pedida" in df.columns:
            ent = pd.to_numeric(df["cantidad_entregada"], errors="coerce")
            ped = pd.to_numeric(df["cantidad_pedida"], errors="coerce")
            exceso = ent > ped * 2.0
            if exceso.any():
                df = _gestionar_limite_superior(
                    df,
                    "cantidad_entregada",
                    exceso,
                    ped,
                    "cantidad_entregada_excede_pedido",
                    cfg,
                    resumen,
                    descartados,
                    entero=True,
                )
    return df


def _tratar_atipicos_promocion(
    df: pd.DataFrame,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty or "descuento_pct" not in df.columns:
        return df
    desc = pd.to_numeric(df["descuento_pct"], errors="coerce")
    invalido = (desc <= 0) | (desc >= 100)
    if invalido.any():
        n = int(invalido.sum())
        _registrar(resumen, "descuento_pct", n, "descuento_promocion_fuera_de_rango")
        eliminadas = df.loc[invalido].copy()
        eliminadas["_motivo_descarte"] = "descuento_promocion_fuera_de_rango"
        descartados.append(eliminadas)
        resumen.filas_eliminadas += n
        df = df.loc[~invalido].copy()
    return df


def _tratar_atipicos_reporte_epidemiologico(
    df: pd.DataFrame,
    cfg: ConfiguracionLimpieza,
    resumen: ResumenAtipicosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if df.empty or "casos_ira" not in df.columns:
        return df

    casos = pd.to_numeric(df["casos_ira"], errors="coerce")
    neg = casos < 0
    if neg.any():
        df = _gestionar_limite_superior(
            df,
            "casos_ira",
            neg,
            0,
            "casos_ira_negativos",
            cfg,
            resumen,
            descartados,
            entero=True,
        )

    if "region" in df.columns:
        mask_total = pd.Series(False, index=df.index)
        topes = pd.Series(np.nan, index=df.index, dtype=float)
        for _, grupo in df.groupby("region"):
            limite = _calcular_limite_superior_robusto(
                grupo["casos_ira"], cfg, piso_minimo=2000.0
            )
            if limite is None:
                continue
            vals = pd.to_numeric(grupo["casos_ira"], errors="coerce")
            ext = vals > limite
            if ext.any():
                mask_total.loc[grupo.index[ext]] = True
                topes.loc[grupo.index[ext]] = round(limite)
        if mask_total.any():
            df = _gestionar_limite_superior(
                df,
                "casos_ira",
                mask_total,
                topes,
                "casos_ira_atipicos_estadisticos",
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
    resumenes: dict[str, ResumenAtipicosTabla] = {
        nombre: ResumenAtipicosTabla() for nombre in trabajo
    }
    descartados_totales: dict[str, pd.DataFrame] = {}

    secuencia = [
        "producto",
        "detalle_venta",
        "venta",
        "inventario",
        "abastecimiento",
        "promocion",
        "reporte_epidemiologico",
    ]
    for nombre in secuencia:
        if nombre not in trabajo:
            continue
        df = trabajo[nombre]
        resumen = resumenes[nombre]
        lista_desc: list[pd.DataFrame] = []

        if nombre == "producto":
            df = _tratar_atipicos_producto(df, cfg, resumen, lista_desc)
        elif nombre == "detalle_venta":
            df = _tratar_atipicos_detalle_venta(
                df, trabajo.get("producto"), cfg, resumen, lista_desc
            )
        elif nombre == "venta":
            df = _tratar_atipicos_venta(df, cfg, resumen, lista_desc)
        elif nombre == "inventario":
            df = _tratar_atipicos_inventario(df, cfg, resumen, lista_desc)
        elif nombre == "abastecimiento":
            df = _tratar_atipicos_abastecimiento(df, cfg, resumen, lista_desc)
        elif nombre == "promocion":
            df = _tratar_atipicos_promocion(df, resumen, lista_desc)
        elif nombre == "reporte_epidemiologico":
            df = _tratar_atipicos_reporte_epidemiologico(df, cfg, resumen, lista_desc)

        trabajo[nombre] = df.reset_index(drop=True)
        if lista_desc:
            descartados_totales[nombre] = pd.concat(lista_desc, ignore_index=True)

    return trabajo, resumenes, descartados_totales
