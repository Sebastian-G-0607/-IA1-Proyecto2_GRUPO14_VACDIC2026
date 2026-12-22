"""Eliminacion de duplicados exactos e identificacion de duplicados logicos."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any, Mapping

import pandas as pd

from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.esquema import DEFINICION_TABLAS, ORDEN_TOPOLOGICO_TABLAS


@dataclass(slots=True)
class ResumenDuplicadosTabla:
    """Contadores de duplicados exactos y logicos detectados y eliminados por tabla."""

    duplicados_exactos_detectados: int = 0
    duplicados_exactos_eliminados: int = 0
    duplicados_logicos_detectados: int = 0
    duplicados_logicos_eliminados: int = 0


def _clave_texto(valor: Any) -> str | None:
    if valor is None or pd.isna(valor):
        return None
    texto = " ".join(str(valor).strip().lower().split())
    return texto if texto else None


def _eliminar_duplicados_exactos_y_pk(
    df: pd.DataFrame,
    pk_cols: tuple[str, ...],
    resumen: ResumenDuplicadosTabla,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Elimina filas completamente duplicadas y conflictos de llave primaria."""
    if df.empty:
        return df, pd.DataFrame()

    exactos_mask = df.duplicated(keep="first")
    cant_exactos = int(exactos_mask.sum())
    if cant_exactos > 0:
        resumen.duplicados_exactos_detectados += cant_exactos
        resumen.duplicados_exactos_eliminados += cant_exactos
        df = df.loc[~exactos_mask].copy()

    logicos_pk = pd.DataFrame()
    if pk_cols and all(c in df.columns for c in pk_cols):
        pk_dup_mask = df.duplicated(subset=list(pk_cols), keep=False)
        if pk_dup_mask.any():
            df = df.copy()
            df["_orden_orig"] = range(len(df))
            df["_nulos_fila"] = df.isna().sum(axis=1)
            df = df.sort_values(by=["_nulos_fila", "_orden_orig"], kind="mergesort")
            extra_pk = df.duplicated(subset=list(pk_cols), keep="first")
            cant_pk = int(extra_pk.sum())
            if cant_pk > 0:
                logicos_pk = df.loc[extra_pk].drop(columns=["_orden_orig", "_nulos_fila"]).copy()
                logicos_pk["_motivo_duplicado"] = "llave_primaria_duplicada"
                resumen.duplicados_logicos_detectados += cant_pk
                resumen.duplicados_logicos_eliminados += cant_pk
                df = df.loc[~extra_pk]
            df = df.sort_values(by=["_orden_orig"], kind="mergesort").drop(
                columns=["_orden_orig", "_nulos_fila"]
            )

    return df.reset_index(drop=True), logicos_pk


def _deduplicar_por_clave_natural(
    df: pd.DataFrame,
    pk_col: str,
    clave_cols: tuple[str, ...],
    ignorar_nulos_clave: bool,
    resumen: ResumenDuplicadosTabla,
) -> tuple[pd.DataFrame, dict[int, int], pd.DataFrame]:
    """Consolidacion de duplicados logicos en tablas de catalogo con remapeo de IDs."""
    if df.empty or pk_col not in df.columns or not all(c in df.columns for c in clave_cols):
        return df, {}, pd.DataFrame()

    mapeo_ids: dict[int, int] = {}
    claves_vistas: dict[tuple[Any, ...], int] = {}
    indices_eliminar: list[int] = []
    registros_dup: list[dict[str, Any]] = []

    ordenado = df.copy()
    ordenado["_pk_num"] = pd.to_numeric(ordenado[pk_col], errors="coerce")
    ordenado = ordenado.sort_values(by=["_pk_num"], kind="mergesort", na_position="last")

    for idx, fila in ordenado.iterrows():
        partes: list[Any] = []
        tiene_nulo = False
        for col in clave_cols:
            val = fila[col]
            if val is None or pd.isna(val):
                tiene_nulo = True
                partes.append(None)
            elif isinstance(val, str):
                partes.append(_clave_texto(val))
            else:
                partes.append(val)

        if ignorar_nulos_clave and tiene_nulo:
            continue

        clave = tuple(partes)
        pk_val = fila["_pk_num"]
        if pd.isna(pk_val):
            continue
        pk_int = int(pk_val)

        if clave not in claves_vistas:
            claves_vistas[clave] = pk_int
        else:
            id_canonico = claves_vistas[clave]
            mapeo_ids[pk_int] = id_canonico
            indices_eliminar.append(idx)
            registros_dup.append(
                {
                    f"{pk_col}_original": id_canonico,
                    f"{pk_col}_duplicado": pk_int,
                    "clave_natural": str(clave),
                    "_motivo_duplicado": f"clave_natural_duplicada_{'_'.join(clave_cols)}",
                }
            )

    if not indices_eliminar:
        return df.reset_index(drop=True), {}, pd.DataFrame()

    cant = len(indices_eliminar)
    resumen.duplicados_logicos_detectados += cant
    resumen.duplicados_logicos_eliminados += cant
    salida = df.drop(index=indices_eliminar).reset_index(drop=True)
    return salida, mapeo_ids, pd.DataFrame(registros_dup)


def _deduplicar_tabla_hechos_unica(
    df: pd.DataFrame,
    clave_cols: tuple[str, ...],
    resumen: ResumenDuplicadosTabla,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Deduplica tablas con restriccion UNIQUE compuesta conservando el registro mas completo."""
    if df.empty or not all(c in df.columns for c in clave_cols):
        return df, pd.DataFrame()

    trabajo = df.copy()
    clave_norm_cols: list[str] = []
    for col in clave_cols:
        col_aux = f"_k_{col}"
        if pd.api.types.is_object_dtype(trabajo[col]) or pd.api.types.is_string_dtype(trabajo[col]):
            trabajo[col_aux] = trabajo[col].map(_clave_texto)
        else:
            trabajo[col_aux] = trabajo[col]
        clave_norm_cols.append(col_aux)

    trabajo["_orden_orig"] = range(len(trabajo))
    trabajo["_nulos_fila"] = trabajo.isna().sum(axis=1)
    trabajo = trabajo.sort_values(by=["_nulos_fila", "_orden_orig"], kind="mergesort")
    dup_mask = trabajo.duplicated(subset=clave_norm_cols, keep="first")

    if not dup_mask.any():
        return df.reset_index(drop=True), pd.DataFrame()

    cant = int(dup_mask.sum())
    resumen.duplicados_logicos_detectados += cant
    resumen.duplicados_logicos_eliminados += cant
    detectados = trabajo.loc[dup_mask, list(df.columns)].copy()
    detectados["_motivo_duplicado"] = f"clave_unica_duplicada_{'_'.join(clave_cols)}"
    limpio = (
        trabajo.loc[~dup_mask]
        .sort_values(by=["_orden_orig"], kind="mergesort")[list(df.columns)]
        .reset_index(drop=True)
    )
    return limpio, detectados


def _construir_firmas_canasta(detalle_df: pd.DataFrame) -> dict[int, tuple[tuple[int, int, float, float], ...]]:
    """Genera una firma canonica de productos y cantidades por venta_id."""
    if detalle_df.empty or not {"venta_id", "producto_id", "cantidad", "precio_unitario"}.issubset(
        detalle_df.columns
    ):
        return {}

    firmas: dict[int, list[tuple[int, int, float, float]]] = {}
    tiene_desc = "descuento" in detalle_df.columns

    for _, fila in detalle_df.iterrows():
        vid = fila["venta_id"]
        pid = fila["producto_id"]
        cant = fila["cantidad"]
        precio = fila["precio_unitario"]
        desc = fila["descuento"] if tiene_desc else 0.0
        if pd.isna(vid) or pd.isna(pid) or pd.isna(cant) or pd.isna(precio):
            continue
        desc_val = 0.0 if pd.isna(desc) else round(float(desc), 2)
        item = (int(pid), int(cant), round(float(precio), 2), desc_val)
        firmas.setdefault(int(vid), []).append(item)

    return {vid: tuple(sorted(items)) for vid, items in firmas.items()}


def _detectar_duplicados_logicos_venta(
    venta_df: pd.DataFrame,
    detalle_df: pd.DataFrame | None,
    configuracion: ConfiguracionLimpieza,
    resumen_venta: ResumenDuplicadosTabla,
) -> tuple[pd.DataFrame, set[int], pd.DataFrame]:
    """Detecta duplicados logicos en ventas preservando transacciones legitimas."""
    requeridas = {"venta_id", "fecha", "sucursal_id", "total"}
    if venta_df.empty or not requeridas.issubset(venta_df.columns):
        return venta_df, set(), pd.DataFrame()

    firmas_canasta = _construir_firmas_canasta(detalle_df) if detalle_df is not None else {}
    tiene_detalles = detalle_df is not None and not detalle_df.empty

    trabajo = venta_df.copy()
    trabajo["_ts"] = pd.to_datetime(trabajo["fecha"], errors="coerce")
    trabajo["_vid_num"] = pd.to_numeric(trabajo["venta_id"], errors="coerce")
    trabajo["_total_num"] = pd.to_numeric(trabajo["total"], errors="coerce")
    trabajo["_cid_num"] = (
        pd.to_numeric(trabajo["cliente_id"], errors="coerce")
        if "cliente_id" in trabajo.columns
        else pd.Series(pd.NA, index=trabajo.index)
    )
    trabajo = trabajo.sort_values(
        by=["sucursal_id", "_ts", "_vid_num"], kind="mergesort", na_position="last"
    )

    ventana_max = max(
        configuracion.ventana_duplicado_venta_segundos,
        configuracion.ventana_duplicado_anonimo_segundos,
    )
    tolerancia = configuracion.tolerancia_total_venta

    recientes_por_sucursal: dict[Any, deque[dict[str, Any]]] = {}
    ventas_dup_ids: set[int] = set()
    indices_dup: list[int] = []
    hallazgos: list[dict[str, Any]] = []

    for idx, fila in trabajo.iterrows():
        ts = fila["_ts"]
        vid_num = fila["_vid_num"]
        tot_num = fila["_total_num"]
        suc = fila["sucursal_id"]
        cid_num = fila["_cid_num"]

        if pd.isna(ts) or pd.isna(vid_num) or pd.isna(tot_num) or pd.isna(suc):
            continue

        vid = int(vid_num)
        cid = None if pd.isna(cid_num) else int(cid_num)
        tot = float(tot_num)
        canasta = firmas_canasta.get(vid)

        cola = recientes_por_sucursal.setdefault(suc, deque())
        while cola and (ts - cola[0]["ts"]).total_seconds() > ventana_max:
            cola.popleft()

        duplicado_de: dict[str, Any] | None = None
        diferencia_match = 0.0
        motivo_match = ""

        for previo in reversed(cola):
            delta = (ts - previo["ts"]).total_seconds()
            if delta < 0:
                continue
            if abs(tot - previo["total"]) > tolerancia:
                continue

            if cid is not None and previo["cliente_id"] == cid:
                if delta > configuracion.ventana_duplicado_venta_segundos:
                    continue
                if tiene_detalles and canasta is not None and previo["canasta"] is not None:
                    if canasta != previo["canasta"]:
                        continue
                duplicado_de = previo
                diferencia_match = delta
                motivo_match = "venta_duplicada_mismo_cliente_ventana_corta"
                break

            if cid is None and previo["cliente_id"] is None:
                if tiene_detalles:
                    if delta > configuracion.ventana_duplicado_anonimo_segundos:
                        continue
                    if canasta is None or previo["canasta"] is None or canasta != previo["canasta"]:
                        continue
                elif delta > 0:
                    continue
                duplicado_de = previo
                diferencia_match = delta
                motivo_match = "venta_anonima_duplicada_misma_canasta_y_segundo"
                break

        if duplicado_de is not None:
            ventas_dup_ids.add(vid)
            indices_dup.append(idx)
            hallazgos.append(
                {
                    "venta_id_original": duplicado_de["venta_id"],
                    "venta_id_duplicada": vid,
                    "sucursal_id": suc,
                    "cliente_id": cid,
                    "diferencia_segundos": round(float(diferencia_match), 3),
                    "total": round(tot, 2),
                    "motivo": motivo_match,
                }
            )
        else:
            cola.append(
                {
                    "venta_id": vid,
                    "ts": ts,
                    "cliente_id": cid,
                    "total": tot,
                    "canasta": canasta,
                }
            )

    if not hallazgos:
        return venta_df.reset_index(drop=True), set(), pd.DataFrame()

    resumen_venta.duplicados_logicos_detectados += len(hallazgos)
    detectados_df = pd.DataFrame(hallazgos)

    if configuracion.eliminar_duplicados_logicos_venta:
        resumen_venta.duplicados_logicos_eliminados += len(indices_dup)
        salida = venta_df.drop(index=indices_dup).reset_index(drop=True)
        return salida, ventas_dup_ids, detectados_df

    return venta_df.reset_index(drop=True), set(), detectados_df


def _aplicar_remapeo_foraneas(
    tablas: dict[str, pd.DataFrame],
    mapeos: Mapping[str, Mapping[int, int]],
) -> None:
    """Actualiza llaves foraneas en tablas hijas cuando entidades padre fueron consolidadas."""
    for nombre_tabla, df in tablas.items():
        definicion = DEFINICION_TABLAS.get(nombre_tabla)
        if definicion is None or df.empty:
            continue
        for fk in definicion.llaves_foraneas:
            mapa = mapeos.get(fk.tabla_padre)
            if not mapa or fk.columna not in df.columns:
                continue
            df[fk.columna] = df[fk.columna].map(
                lambda v, m=mapa: m.get(int(v), v) if not pd.isna(v) else v
            )
            if pd.api.types.is_numeric_dtype(df[fk.columna]):
                numerica = pd.to_numeric(df[fk.columna], errors="coerce")
                if (numerica.isna() | (numerica % 1 == 0)).all():
                    df[fk.columna] = numerica.astype("Int64")


def eliminar_duplicados_tablas(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, ResumenDuplicadosTabla],
    dict[str, pd.DataFrame],
    dict[str, dict[int, int]],
]:
    """Elimina duplicados exactos e identifica/gestiona duplicados logicos preservando integridad."""
    cfg = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenDuplicadosTabla] = {
        nombre: ResumenDuplicadosTabla() for nombre in trabajo
    }
    detectados_logicos: dict[str, list[pd.DataFrame]] = {}
    mapeos_ids: dict[str, dict[int, int]] = {}

    orden = [t for t in ORDEN_TOPOLOGICO_TABLAS if t in trabajo] + [
        t for t in trabajo if t not in ORDEN_TOPOLOGICO_TABLAS
    ]

    for nombre in orden:
        definicion = DEFINICION_TABLAS.get(nombre)
        pk_cols = definicion.llave_primaria if definicion else ()
        df, log_pk = _eliminar_duplicados_exactos_y_pk(trabajo[nombre], pk_cols, resumenes[nombre])
        trabajo[nombre] = df
        if not log_pk.empty:
            detectados_logicos.setdefault(nombre, []).append(log_pk)

    reglas_catalogo: tuple[tuple[str, str, tuple[str, ...], bool], ...] = (
        ("laboratorio", "laboratorio_id", ("nombre",), True),
        ("sucursal", "sucursal_id", ("nombre",), True),
        ("cliente", "cliente_id", ("correo",), True),
        ("enfermedad", "enfermedad_id", ("nombre",), True),
        ("producto", "producto_id", ("nombre", "presentacion"), True),
    )

    for tabla_cat, pk_col, clave_cols, ign_nulo in reglas_catalogo:
        if tabla_cat not in trabajo:
            continue
        df_limpio, mapa, log_cat = _deduplicar_por_clave_natural(
            trabajo[tabla_cat], pk_col, clave_cols, ign_nulo, resumenes[tabla_cat]
        )
        trabajo[tabla_cat] = df_limpio
        if mapa:
            mapeos_ids[tabla_cat] = mapa
            _aplicar_remapeo_foraneas(trabajo, {tabla_cat: mapa})
        if not log_cat.empty:
            detectados_logicos.setdefault(tabla_cat, []).append(log_cat)

    claves_hechos: dict[str, tuple[str, ...]] = {
        "usuario_app": ("usuario",),
        "inventario": ("producto_id", "sucursal_id", "fecha"),
        "reporte_epidemiologico": ("region", "semana_inicio"),
        "producto_enfermedad": ("producto_id", "enfermedad_id"),
        "abastecimiento": (
            "laboratorio_id",
            "producto_id",
            "sucursal_id",
            "fecha_pedido",
            "cantidad_pedida",
            "estado",
        ),
    }

    for tabla_h, clave_cols in claves_hechos.items():
        if tabla_h not in trabajo:
            continue
        df_limpio, log_h = _deduplicar_tabla_hechos_unica(
            trabajo[tabla_h], clave_cols, resumenes[tabla_h]
        )
        trabajo[tabla_h] = df_limpio
        if not log_h.empty:
            detectados_logicos.setdefault(tabla_h, []).append(log_h)

    if "venta" in trabajo:
        detalle_ref = trabajo.get("detalle_venta")
        venta_limpia, ventas_eliminadas, log_venta = _detectar_duplicados_logicos_venta(
            trabajo["venta"], detalle_ref, cfg, resumenes["venta"]
        )
        trabajo["venta"] = venta_limpia
        if not log_venta.empty:
            detectados_logicos.setdefault("venta", []).append(log_venta)

        if ventas_eliminadas and "detalle_venta" in trabajo and "venta_id" in trabajo["detalle_venta"].columns:
            det_df = trabajo["detalle_venta"]
            mask_cascada = det_df["venta_id"].isin(ventas_eliminadas)
            cant_cascada = int(mask_cascada.sum())
            if cant_cascada > 0:
                resumenes["detalle_venta"].duplicados_logicos_detectados += cant_cascada
                resumenes["detalle_venta"].duplicados_logicos_eliminados += cant_cascada
                eliminados_det = det_df.loc[mask_cascada].copy()
                eliminados_det["_motivo_duplicado"] = "cascada_venta_duplicada_logica"
                detectados_logicos.setdefault("detalle_venta", []).append(eliminados_det)
                trabajo["detalle_venta"] = det_df.loc[~mask_cascada].reset_index(drop=True)

    salida_logicos = {
        nombre: pd.concat(partes, ignore_index=True)
        for nombre, partes in detectados_logicos.items()
        if partes
    }
    return trabajo, resumenes, salida_logicos, mapeos_ids
