"""Validacion y preservacion de integridad referencial y consistencia entre tablas."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

import pandas as pd

from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.esquema import DEFINICION_TABLAS, ORDEN_TOPOLOGICO_TABLAS


@dataclass(slots=True)
class ResumenIntegridadTabla:
    """Metricas de integridad referencial y reconciliacion aplicadas a una tabla."""

    huerfanos_eliminados: int = 0
    fk_nulificadas: int = 0
    duplicados_post_remapeo_eliminados: int = 0
    totales_recalculados: int = 0


def _convertir_enteros_si_aplica(df: pd.DataFrame, nombre_tabla: str) -> pd.DataFrame:
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None or df.empty:
        return df
    salida = df.copy()
    for col in definicion.columnas_enteras:
        if col not in salida.columns:
            continue
        numerica = pd.to_numeric(salida[col], errors="coerce")
        if (numerica.isna() | (numerica % 1 == 0)).all():
            salida[col] = numerica.astype("Int64")
    return salida


def aplicar_integridad_referencial(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
    mapeos_ids: Mapping[str, Mapping[int, int]] | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, ResumenIntegridadTabla], dict[str, pd.DataFrame]]:
    """Garantiza integridad referencial, unicidad post-remapeo y consistencia de totales."""
    cfg = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenIntegridadTabla] = {
        nombre: ResumenIntegridadTabla() for nombre in trabajo
    }
    descartados_totales: dict[str, list[pd.DataFrame]] = {}

    orden = [t for t in ORDEN_TOPOLOGICO_TABLAS if t in trabajo] + [
        t for t in trabajo if t not in ORDEN_TOPOLOGICO_TABLAS
    ]

    if mapeos_ids:
        for nombre in orden:
            definicion = DEFINICION_TABLAS.get(nombre)
            df = trabajo[nombre]
            if definicion is None or df.empty:
                continue
            for fk in definicion.llaves_foraneas:
                mapa = mapeos_ids.get(fk.tabla_padre)
                if not mapa or fk.columna not in df.columns:
                    continue
                df[fk.columna] = df[fk.columna].map(
                    lambda v, m=mapa: m.get(int(v), v) if not pd.isna(v) else v
                )
            trabajo[nombre] = _convertir_enteros_si_aplica(df, nombre)

    for nombre in orden:
        definicion = DEFINICION_TABLAS.get(nombre)
        df = trabajo[nombre]
        if definicion is None or df.empty:
            continue

        resumen = resumenes[nombre]
        df = df.copy()

        for fk in definicion.llaves_foraneas:
            if fk.tabla_padre not in trabajo or fk.columna not in df.columns:
                continue
            padre_df = trabajo[fk.tabla_padre]
            if fk.columna_padre not in padre_df.columns:
                continue

            ids_validos = set(
                pd.to_numeric(padre_df[fk.columna_padre], errors="coerce").dropna().astype(int)
            )
            col_num = pd.to_numeric(df[fk.columna], errors="coerce")
            invalido = col_num.notna() & (~col_num.map(lambda v: int(v) in ids_validos if not pd.isna(v) else True))

            if not invalido.any():
                continue

            cant = int(invalido.sum())
            if fk.permite_nulo:
                df.loc[invalido, fk.columna] = pd.NA
                resumen.fk_nulificadas += cant
            else:
                eliminadas = df.loc[invalido].copy()
                eliminadas["_motivo_descarte"] = f"fk_huerfana_{fk.columna}_hacia_{fk.tabla_padre}"
                descartados_totales.setdefault(nombre, []).append(eliminadas)
                resumen.huerfanos_eliminados += cant
                df = df.loc[~invalido].copy()

        # Revalidar restricciones dependientes de llaves foraneas nulificadas
        if nombre == "promocion" and {"producto_id", "categoria"}.issubset(df.columns):
            sin_alcance = df["producto_id"].isna() & df["categoria"].isna()
            if sin_alcance.any():
                eliminadas = df.loc[sin_alcance].copy()
                eliminadas["_motivo_descarte"] = "promocion_sin_alcance_tras_fk"
                descartados_totales.setdefault(nombre, []).append(eliminadas)
                resumen.huerfanos_eliminados += int(sin_alcance.sum())
                df = df.loc[~sin_alcance].copy()

        if nombre == "usuario_app" and {"rol", "cliente_id", "sucursal_id"}.issubset(df.columns):
            invalido_rol = ((df["rol"] == "cliente") & df["cliente_id"].isna()) | (
                (df["rol"] == "farmaceutico") & df["sucursal_id"].isna()
            )
            if invalido_rol.any():
                eliminadas = df.loc[invalido_rol].copy()
                eliminadas["_motivo_descarte"] = "usuario_app_inconsistente_tras_fk"
                descartados_totales.setdefault(nombre, []).append(eliminadas)
                resumen.huerfanos_eliminados += int(invalido_rol.sum())
                df = df.loc[~invalido_rol].copy()

        # Consolidar posibles colisiones de clave unica tras remapeo de entidades
        if nombre == "producto_enfermedad" and {"producto_id", "enfermedad_id"}.issubset(df.columns):
            dup = df.duplicated(subset=["producto_id", "enfermedad_id"], keep="first")
            if dup.any():
                resumen.duplicados_post_remapeo_eliminados += int(dup.sum())
                df = df.loc[~dup].copy()

        if nombre == "inventario" and {"producto_id", "sucursal_id", "fecha", "existencias"}.issubset(
            df.columns
        ):
            dup = df.duplicated(subset=["producto_id", "sucursal_id", "fecha"], keep=False)
            if dup.any():
                antes = len(df)
                df = (
                    df.sort_values(by=["inventario_id"], kind="mergesort")
                    .groupby(["producto_id", "sucursal_id", "fecha"], as_index=False)
                    .agg({"inventario_id": "first", "existencias": "sum"})
                )
                cols_orig = [c for c in definicion.columnas if c in df.columns]
                df = df[cols_orig]
                resumen.duplicados_post_remapeo_eliminados += antes - len(df)

        trabajo[nombre] = _convertir_enteros_si_aplica(df.reset_index(drop=True), nombre)

    # Reconciliar venta.total con detalle_venta
    if (
        cfg.recalcular_totales_venta
        and "venta" in trabajo
        and "detalle_venta" in trabajo
        and not trabajo["venta"].empty
        and {"venta_id", "total"}.issubset(trabajo["venta"].columns)
        and {"venta_id", "cantidad", "precio_unitario"}.issubset(trabajo["detalle_venta"].columns)
    ):
        det = trabajo["detalle_venta"].copy()
        if not det.empty:
            det_cant = pd.to_numeric(det["cantidad"], errors="coerce")
            det_pu = pd.to_numeric(det["precio_unitario"], errors="coerce")
            det_desc = (
                pd.to_numeric(det["descuento"], errors="coerce").fillna(0.0)
                if "descuento" in det.columns
                else pd.Series(0.0, index=det.index)
            )
            det["_sub"] = det_cant * det_pu * (1.0 - det_desc / 100.0)
            totales_calc = det.groupby("venta_id")["_sub"].sum().round(2).to_dict()
        else:
            totales_calc = {}

        venta_df = trabajo["venta"].copy()
        recalculados = 0
        for idx in venta_df.index:
            vid = venta_df.at[idx, "venta_id"]
            if pd.isna(vid):
                continue
            vid_int = int(vid)
            if vid_int in totales_calc:
                esperado = float(totales_calc[vid_int])
                actual = float(pd.to_numeric(venta_df.at[idx, "total"], errors="coerce"))
                if pd.isna(actual) or abs(actual - esperado) > cfg.tolerancia_total_venta:
                    venta_df.at[idx, "total"] = esperado
                    recalculados += 1
        resumenes["venta"].totales_recalculados += recalculados

        if cfg.eliminar_ventas_sin_detalle and not det.empty:
            sin_det = ~venta_df["venta_id"].isin(set(totales_calc.keys()))
            if sin_det.any():
                eliminadas = venta_df.loc[sin_det].copy()
                eliminadas["_motivo_descarte"] = "venta_sin_detalle"
                descartados_totales.setdefault("venta", []).append(eliminadas)
                resumenes["venta"].huerfanos_eliminados += int(sin_det.sum())
                venta_df = venta_df.loc[~sin_det].copy()

        trabajo["venta"] = venta_df.reset_index(drop=True)

    salida_desc = {
        nombre: pd.concat(partes, ignore_index=True)
        for nombre, partes in descartados_totales.items()
        if partes
    }
    return trabajo, resumenes, salida_desc


def verificar_integridad_referencial(tablas: Mapping[str, pd.DataFrame]) -> list[str]:
    """Verifica llaves primarias, nulos en PK/FK obligatorias y referencias entre tablas."""
    violaciones: list[str] = []

    for nombre, df in tablas.items():
        definicion = DEFINICION_TABLAS.get(nombre)
        if definicion is None or df.empty:
            continue

        pk_cols = [c for c in definicion.llave_primaria if c in df.columns]
        if pk_cols:
            if df[pk_cols].isna().any().any():
                violaciones.append(f"{nombre}: existen valores nulos en la llave primaria {pk_cols}.")
            if df.duplicated(subset=pk_cols).any():
                violaciones.append(f"{nombre}: existen duplicados en la llave primaria {pk_cols}.")

        for fk in definicion.llaves_foraneas:
            if fk.columna not in df.columns or fk.tabla_padre not in tablas:
                continue
            padre_df = tablas[fk.tabla_padre]
            if fk.columna_padre not in padre_df.columns:
                continue

            if not fk.permite_nulo and df[fk.columna].isna().any():
                violaciones.append(f"{nombre}.{fk.columna}: contiene nulos no permitidos.")

            ids_padre = set(
                pd.to_numeric(padre_df[fk.columna_padre], errors="coerce").dropna().astype(int)
            )
            valores_hijos = pd.to_numeric(df[fk.columna], errors="coerce").dropna().astype(int)
            huerfanos = set(valores_hijos) - ids_padre
            if huerfanos:
                violaciones.append(
                    f"{nombre}.{fk.columna}: {len(huerfanos)} referencias huerfanas hacia "
                    f"{fk.tabla_padre}.{fk.columna_padre}."
                )

    return violaciones
