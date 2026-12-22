"""Deteccion y tratamiento justificado de valores nulos por tabla y columna."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np
import pandas as pd

from limpieza_datos._utilidades import (
    convertir_enteros_nullable,
    descartar_filas,
    es_nulo_escalar,
    quitar_acentos,
)
from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.esquema import DEFINICION_TABLAS, ORDEN_TOPOLOGICO_TABLAS
from limpieza_datos.fechas import parsear_valor_fecha

_SENTINELAS_NULO = frozenset(
    {"", "null", "none", "nan", "na", "n/a", "n.a.", r"\n", "-", "--", "sin dato"}
)
_VALORES_VERDADERO = frozenset({"true", "t", "1", "si", "sí", "s", "yes", "y"})
_VALORES_FALSO = frozenset({"false", "f", "0", "no", "n"})
_PATRON_MONEDA = re.compile(r"^\s*(?:Q|\$|GTQ)\s*", re.IGNORECASE)

_MAPAS_CATEGORICOS: dict[tuple[str, str], tuple[dict[str, str], tuple[str, ...]]] = {
    ("laboratorio", "tipo"): (
        {"marca": "marca", "generico": "generico", "gen": "generico"},
        ("marca", "generico"),
    ),
    ("sucursal", "estado"): (
        {"abierta": "abierta", "activa": "abierta", "cerrada": "cerrada", "inactiva": "cerrada"},
        ("abierta", "cerrada"),
    ),
    ("cliente", "genero"): (
        {
            "f": "F",
            "femenino": "F",
            "mujer": "F",
            "m": "M",
            "masculino": "M",
            "hombre": "M",
            "o": "O",
            "otro": "O",
        },
        ("F", "M", "O"),
    ),
    ("evento_sucursal", "tipo"): (
        {
            "apertura": "apertura",
            "cierre_temporal": "cierre_temporal",
            "cierre temporal": "cierre_temporal",
            "remodelacion": "remodelacion",
            "cambio_horario": "cambio_horario",
            "cambio horario": "cambio_horario",
        },
        ("apertura", "cierre_temporal", "remodelacion", "cambio_horario"),
    ),
    ("abastecimiento", "estado"): (
        {
            "entregado": "entregado",
            "completo": "entregado",
            "parcial": "parcial",
            "no_surtido": "no_surtido",
            "no surtido": "no_surtido",
            "cancelado": "no_surtido",
        },
        ("entregado", "parcial", "no_surtido"),
    ),
    ("enfermedad", "origen"): (
        {"comun": "comun", "ficticia": "ficticia"},
        ("comun", "ficticia"),
    ),
    ("enfermedad", "gravedad"): (
        {"leve": "leve", "moderada": "moderada", "grave": "grave"},
        ("leve", "moderada", "grave"),
    ),
    ("usuario_app", "rol"): (
        {"cliente": "cliente", "farmaceutico": "farmaceutico", "gerente": "gerente"},
        ("cliente", "farmaceutico", "gerente"),
    ),
}


@dataclass(slots=True)
class ResumenNulosTabla:
    """Metricas de valores nulos detectados, imputados, descartados y conservados."""

    nulos_detectados_por_columna: dict[str, int] = field(default_factory=dict)
    nulos_imputados_por_columna: dict[str, int] = field(default_factory=dict)
    filas_descartadas: int = 0
    nulos_permitidos_conservados: int = 0

    @property
    def nulos_detectados_total(self) -> int:
        return sum(self.nulos_detectados_por_columna.values())

    @property
    def nulos_imputados_total(self) -> int:
        return sum(self.nulos_imputados_por_columna.values())


def normalizar_sentinelas_nulos(df: pd.DataFrame) -> pd.DataFrame:
    """Convierte representaciones textuales vacias o sentinelas de nulo en valores NA reales."""
    salida = df.copy(deep=True)
    for col in salida.columns:
        if pd.api.types.is_object_dtype(salida[col]) or pd.api.types.is_string_dtype(salida[col]):
            salida[col] = salida[col].map(
                lambda v: None
                if es_nulo_escalar(v)
                else (
                    None
                    if isinstance(v, str) and v.strip().lower() in _SENTINELAS_NULO
                    else (v.strip() if isinstance(v, str) else v)
                )
            )
    return salida


def coercer_serie_booleana(serie: pd.Series) -> pd.Series:
    """Convierte representaciones booleanas comunes a bool/None sin perder nulos."""

    def _parsear(valor: Any) -> bool | None:
        if es_nulo_escalar(valor):
            return None
        if isinstance(valor, (bool, np.bool_)):
            return bool(valor)
        if isinstance(valor, (int, np.integer)) and valor in (0, 1):
            return bool(valor)
        if isinstance(valor, (float, np.floating)) and valor in (0.0, 1.0):
            return bool(int(valor))
        texto = str(valor).strip().lower()
        if texto in _VALORES_VERDADERO:
            return True
        if texto in _VALORES_FALSO:
            return False
        return None

    return serie.map(_parsear)


def coercer_serie_numerica(serie: pd.Series) -> pd.Series:
    """Convierte valores numericos (incluyendo cadenas con simbolo monetario) a float/NaN."""

    def _limpiar(valor: Any) -> Any:
        if es_nulo_escalar(valor):
            return np.nan
        if isinstance(valor, (int, float, np.number)) and not isinstance(valor, (bool, np.bool_)):
            return valor
        texto = _PATRON_MONEDA.sub("", str(valor).strip())
        if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", texto):
            return texto.replace(",", "")
        if re.fullmatch(r"-?\d+,\d{1,2}", texto):
            return texto.replace(",", ".")
        return texto

    return pd.to_numeric(serie.map(_limpiar), errors="coerce")


def _parsear_fechas_aux(serie: pd.Series, solo_fecha: bool = False) -> pd.Series:
    return pd.Series(
        [parsear_valor_fecha(v, solo_fecha=solo_fecha)[0] for v in serie],
        index=serie.index,
        dtype="datetime64[ns]",
    )


def _moda_valida(serie: pd.Series, permitidos: tuple[str, ...] | None = None, respaldo: str = "") -> str:
    validos = serie.dropna().astype(str).str.strip()
    if permitidos is not None:
        validos = validos[validos.isin(permitidos)]
    return str(validos.mode().iloc[0]) if not validos.empty else respaldo


def _registrar_imputacion(resumen: ResumenNulosTabla, columna: str, cantidad: int) -> None:
    if cantidad > 0:
        resumen.nulos_imputados_por_columna[columna] = (
            resumen.nulos_imputados_por_columna.get(columna, 0) + int(cantidad)
        )


def _imputar_constante(
    df: pd.DataFrame, columna: str, valor: Any, resumen: ResumenNulosTabla
) -> None:
    if columna in df.columns:
        nulos = df[columna].isna()
        if nulos.any():
            df.loc[nulos, columna] = valor
            _registrar_imputacion(resumen, columna, int(nulos.sum()))


def _normalizar_categoricos_tabla(df: pd.DataFrame, nombre_tabla: str) -> None:
    for (tabla, col), (mapa, permitidos) in _MAPAS_CATEGORICOS.items():
        if tabla != nombre_tabla or col not in df.columns:
            continue

        def _conv(valor: Any, m: Mapping[str, str] = mapa, p: tuple[str, ...] = permitidos) -> str | None:
            if es_nulo_escalar(valor):
                return None
            clave = quitar_acentos(str(valor).strip().lower())
            if clave in m:
                return m[clave]
            return clave if clave in p else None

        df[col] = df[col].map(_conv)


def _aplicar_tipos_basicos(df: pd.DataFrame, nombre_tabla: str) -> pd.DataFrame:
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None:
        return df
    salida = df.copy()
    for col in definicion.columnas_enteras + definicion.columnas_decimales:
        if col in salida.columns:
            salida[col] = coercer_serie_numerica(salida[col])
    for col in definicion.columnas_booleanas:
        if col in salida.columns:
            salida[col] = coercer_serie_booleana(salida[col])
    return salida


def _imputar_sucursal(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    _imputar_constante(df, "estado", "abierta", resumen)
    if "region" in df.columns and df["region"].isna().any():
        _imputar_constante(df, "region", _moda_valida(df["region"], respaldo="Sin especificar"), resumen)

    if "fecha_apertura" in df.columns and df["fecha_apertura"].isna().any() and "sucursal_id" in df.columns:
        fechas_min: dict[Any, pd.Timestamp] = {}
        for tabla_ref, col_fecha in (("venta", "fecha"), ("inventario", "fecha")):
            if tabla_ref in tablas and {"sucursal_id", col_fecha}.issubset(tablas[tabla_ref].columns):
                ref = tablas[tabla_ref][["sucursal_id", col_fecha]].dropna()
                if not ref.empty:
                    ref = ref.assign(_f=_parsear_fechas_aux(ref[col_fecha])).dropna(subset=["_f"])
                    for suc_id, min_f in ref.groupby("sucursal_id")["_f"].min().items():
                        if suc_id not in fechas_min or min_f < fechas_min[suc_id]:
                            fechas_min[suc_id] = min_f
        imputadas = 0
        for idx in df.index[df["fecha_apertura"].isna()]:
            suc_id = df.at[idx, "sucursal_id"]
            if suc_id in fechas_min:
                df.at[idx, "fecha_apertura"] = fechas_min[suc_id].strftime("%Y-%m-%d")
                imputadas += 1
        _registrar_imputacion(resumen, "fecha_apertura", imputadas)
    return df


def _imputar_producto(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    _imputar_constante(df, "principio_activo", "no aplica", resumen)
    _imputar_constante(df, "presentacion", "sin especificar", resumen)
    _imputar_constante(df, "requiere_receta", False, resumen)

    if "categoria" in df.columns and df["categoria"].isna().any():
        mapa_princ: dict[str, str] = {}
        if "principio_activo" in df.columns:
            validos = df.dropna(subset=["categoria", "principio_activo"])
            for princ, grupo in validos.groupby("principio_activo"):
                if str(princ).lower() != "no aplica":
                    mapa_princ[str(princ)] = str(grupo["categoria"].mode().iloc[0])
        nulos = df["categoria"].isna()
        for idx in df.index[nulos]:
            princ = str(df.at[idx, "principio_activo"]) if "principio_activo" in df.columns else ""
            df.at[idx, "categoria"] = mapa_princ.get(princ, "sin categoria")
        _registrar_imputacion(resumen, "categoria", int(nulos.sum()))

    if "precio_venta" in df.columns and df["precio_venta"].isna().any():
        precios_det: dict[Any, float] = {}
        if "detalle_venta" in tablas and {"producto_id", "precio_unitario"}.issubset(
            tablas["detalle_venta"].columns
        ):
            det = tablas["detalle_venta"][["producto_id", "precio_unitario"]].copy()
            det["precio_unitario"] = coercer_serie_numerica(det["precio_unitario"])
            det = det[(det["precio_unitario"] > 0) & det["producto_id"].notna()]
            if not det.empty:
                precios_det = det.groupby("producto_id")["precio_unitario"].median().to_dict()

        validos = df[df["precio_venta"] > 0]
        med_cat = (
            validos.groupby("categoria")["precio_venta"].median().to_dict()
            if "categoria" in df.columns and not validos.empty
            else {}
        )
        med_global = float(validos["precio_venta"].median()) if not validos.empty else np.nan
        imputadas = 0
        for idx in df.index[df["precio_venta"].isna()]:
            pid = df.at[idx, "producto_id"] if "producto_id" in df.columns else None
            cat = df.at[idx, "categoria"] if "categoria" in df.columns else None
            cand = precios_det.get(pid) or med_cat.get(cat) or med_global
            if cand is not None and not pd.isna(cand) and float(cand) > 0:
                df.at[idx, "precio_venta"] = round(float(cand), 2)
                imputadas += 1
        _registrar_imputacion(resumen, "precio_venta", imputadas)

    if "costo" in df.columns and df["costo"].isna().any():
        validos_r = df[(df["costo"] > 0) & (df["precio_venta"] > 0)].copy()
        ratio_cat: dict[Any, float] = {}
        ratio_global = np.nan
        if not validos_r.empty:
            validos_r["_r"] = validos_r["costo"] / validos_r["precio_venta"]
            if "categoria" in validos_r.columns:
                ratio_cat = validos_r.groupby("categoria")["_r"].median().to_dict()
            ratio_global = float(validos_r["_r"].median())
        med_costo = (
            float(df.loc[df["costo"] > 0, "costo"].median()) if (df["costo"] > 0).any() else np.nan
        )
        imputadas = 0
        for idx in df.index[df["costo"].isna()]:
            precio = df.at[idx, "precio_venta"] if "precio_venta" in df.columns else np.nan
            cat = df.at[idx, "categoria"] if "categoria" in df.columns else None
            ratio = ratio_cat.get(cat, ratio_global)
            cand = (
                round(float(precio) * float(ratio), 2)
                if not pd.isna(precio) and float(precio) > 0 and not pd.isna(ratio) and float(ratio) > 0
                else (round(med_costo, 2) if not pd.isna(med_costo) and med_costo > 0 else np.nan)
            )
            if not pd.isna(cand) and cand > 0:
                df.at[idx, "costo"] = cand
                imputadas += 1
        _registrar_imputacion(resumen, "costo", imputadas)
    return df


def _imputar_cliente(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    _imputar_constante(df, "afiliado_lealtad", False, resumen)
    if "correo" in df.columns:
        df["correo"] = df["correo"].map(
            lambda v: None if es_nulo_escalar(v) else str(v).strip().lower()
        )
    if "fecha_registro" in df.columns and df["fecha_registro"].isna().any():
        primera_venta: dict[Any, pd.Timestamp] = {}
        if "venta" in tablas and {"cliente_id", "fecha"}.issubset(tablas["venta"].columns):
            v_ref = tablas["venta"][["cliente_id", "fecha"]].dropna()
            if not v_ref.empty:
                v_ref = v_ref.assign(
                    _cid=coercer_serie_numerica(v_ref["cliente_id"]),
                    _f=_parsear_fechas_aux(v_ref["fecha"]),
                ).dropna(subset=["_cid", "_f"])
                primera_venta = v_ref.groupby("_cid")["_f"].min().to_dict()
        imputadas = 0
        for idx in df.index[df["fecha_registro"].isna()]:
            cid = df.at[idx, "cliente_id"] if "cliente_id" in df.columns else None
            cand = primera_venta.get(cid)
            if cand is not None and not pd.isna(cand):
                if "fecha_nacimiento" in df.columns and not es_nulo_escalar(df.at[idx, "fecha_nacimiento"]):
                    nac, _, _ = parsear_valor_fecha(df.at[idx, "fecha_nacimiento"], solo_fecha=True)
                    if nac is not None and cand < nac:
                        cand = nac
                df.at[idx, "fecha_registro"] = cand.strftime("%Y-%m-%d")
                imputadas += 1
        _registrar_imputacion(resumen, "fecha_registro", imputadas)
    return df


def _imputar_serie_causal(
    df: pd.DataFrame,
    columnas_grupo: list[str],
    columna_fecha: str,
    columna_valor: str,
    resumen: ResumenNulosTabla,
) -> pd.DataFrame:
    """Imputa nulos en series temporales usando solo observaciones pasadas (.ffill())."""
    if columna_valor not in df.columns or not df[columna_valor].isna().any():
        return df
    mascara_nulos_orig = df[columna_valor].isna()
    nulos_antes = int(mascara_nulos_orig.sum())
    if set(columnas_grupo + [columna_fecha]).issubset(df.columns):
        df = df.copy()
        df["_f_ord"] = _parsear_fechas_aux(df[columna_fecha], solo_fecha=True)
        df = df.sort_values(columnas_grupo + ["_f_ord"], kind="mergesort")
        mascara_nulos_ord = df[columna_valor].isna()
        df[columna_valor] = df.groupby(columnas_grupo)[columna_valor].ffill()
        imputadas_mask = mascara_nulos_ord & df[columna_valor].notna()
        if imputadas_mask.any():
            df.loc[imputadas_mask, columna_valor] = df.loc[imputadas_mask, columna_valor].round()
        df = df.drop(columns=["_f_ord"])
    nulos_despues = int(df[columna_valor].isna().sum())
    _registrar_imputacion(resumen, columna_valor, nulos_antes - nulos_despues)
    return df


def _imputar_abastecimiento(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    if (
        "laboratorio_id" in df.columns
        and df["laboratorio_id"].isna().any()
        and "producto_id" in df.columns
        and "producto" in tablas
        and {"producto_id", "laboratorio_id"}.issubset(tablas["producto"].columns)
    ):
        mapa_lab = (
            tablas["producto"][["producto_id", "laboratorio_id"]]
            .dropna()
            .drop_duplicates(subset=["producto_id"])
            .set_index("producto_id")["laboratorio_id"]
            .to_dict()
        )
        imputadas = 0
        for idx in df.index[df["laboratorio_id"].isna()]:
            pid = df.at[idx, "producto_id"]
            if pid in mapa_lab:
                df.at[idx, "laboratorio_id"] = mapa_lab[pid]
                imputadas += 1
        _registrar_imputacion(resumen, "laboratorio_id", imputadas)

    if "estado" in df.columns and df["estado"].isna().any():
        imputadas = 0
        for idx in df.index[df["estado"].isna()]:
            ped = df.at[idx, "cantidad_pedida"] if "cantidad_pedida" in df.columns else np.nan
            ent = df.at[idx, "cantidad_entregada"] if "cantidad_entregada" in df.columns else np.nan
            f_ent = df.at[idx, "fecha_entrega"] if "fecha_entrega" in df.columns else None
            if not pd.isna(ent):
                if float(ent) <= 0:
                    df.at[idx, "estado"] = "no_surtido"
                elif not pd.isna(ped) and float(ent) >= float(ped):
                    df.at[idx, "estado"] = "entregado"
                else:
                    df.at[idx, "estado"] = "parcial"
            else:
                df.at[idx, "estado"] = "no_surtido" if es_nulo_escalar(f_ent) else "entregado"
            imputadas += 1
        _registrar_imputacion(resumen, "estado", imputadas)

    if "cantidad_entregada" in df.columns and df["cantidad_entregada"].isna().any():
        imputadas = 0
        for idx in df.index[df["cantidad_entregada"].isna()]:
            est = df.at[idx, "estado"] if "estado" in df.columns else None
            ped = df.at[idx, "cantidad_pedida"] if "cantidad_pedida" in df.columns else np.nan
            df.at[idx, "cantidad_entregada"] = (
                float(ped) if est == "entregado" and not pd.isna(ped) and float(ped) > 0 else 0.0
            )
            imputadas += 1
        _registrar_imputacion(resumen, "cantidad_entregada", imputadas)
    return df


def _imputar_venta(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    if "total" in df.columns and df["total"].isna().any():
        totales_calc: dict[Any, float] = {}
        if "detalle_venta" in tablas and {"venta_id", "cantidad", "precio_unitario"}.issubset(
            tablas["detalle_venta"].columns
        ):
            det = tablas["detalle_venta"].copy()
            det["cantidad"] = coercer_serie_numerica(det["cantidad"])
            det["precio_unitario"] = coercer_serie_numerica(det["precio_unitario"])
            det["descuento"] = (
                coercer_serie_numerica(det["descuento"]).fillna(0.0)
                if "descuento" in det.columns
                else 0.0
            )
            det = det.dropna(subset=["venta_id", "cantidad", "precio_unitario"])
            if not det.empty:
                det["_sub"] = det["cantidad"] * det["precio_unitario"] * (1.0 - det["descuento"] / 100.0)
                totales_calc = det.groupby("venta_id")["_sub"].sum().round(2).to_dict()
        nulos = df["total"].isna()
        for idx in df.index[nulos]:
            vid = df.at[idx, "venta_id"] if "venta_id" in df.columns else None
            df.at[idx, "total"] = totales_calc.get(vid, 0.0)
        _registrar_imputacion(resumen, "total", int(nulos.sum()))
    return df


def _imputar_detalle_venta(
    df: pd.DataFrame, tablas: Mapping[str, pd.DataFrame], resumen: ResumenNulosTabla
) -> pd.DataFrame:
    _imputar_constante(df, "descuento", 0.0, resumen)
    if (
        "precio_unitario" in df.columns
        and df["precio_unitario"].isna().any()
        and "producto_id" in df.columns
        and "producto" in tablas
        and {"producto_id", "precio_venta"}.issubset(tablas["producto"].columns)
    ):
        mapa_precio = (
            tablas["producto"][["producto_id", "precio_venta"]]
            .dropna()
            .drop_duplicates(subset=["producto_id"])
            .set_index("producto_id")["precio_venta"]
            .to_dict()
        )
        imputadas = 0
        for idx in df.index[df["precio_unitario"].isna()]:
            pid = df.at[idx, "producto_id"]
            if pid in mapa_precio and float(mapa_precio[pid]) > 0:
                df.at[idx, "precio_unitario"] = round(float(mapa_precio[pid]), 2)
                imputadas += 1
        _registrar_imputacion(resumen, "precio_unitario", imputadas)
    return df


def tratar_nulos_tablas(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, ResumenNulosTabla], dict[str, pd.DataFrame]]:
    """Detecta valores nulos y aplica reglas justificadas de imputacion causal o descarte."""
    _ = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenNulosTabla] = {}
    descartados_totales: dict[str, pd.DataFrame] = {}

    for nombre in list(trabajo.keys()):
        df = _aplicar_tipos_basicos(normalizar_sentinelas_nulos(trabajo[nombre]), nombre)
        nulos_col = {col: int(df[col].isna().sum()) for col in df.columns if df[col].isna().any()}
        resumenes[nombre] = ResumenNulosTabla(nulos_detectados_por_columna=nulos_col)
        trabajo[nombre] = df

    orden = [t for t in ORDEN_TOPOLOGICO_TABLAS if t in trabajo] + [
        t for t in trabajo if t not in ORDEN_TOPOLOGICO_TABLAS
    ]

    for nombre in orden:
        df = trabajo[nombre]
        resumen = resumenes[nombre]
        lista_desc: list[pd.DataFrame] = []
        _normalizar_categoricos_tabla(df, nombre)

        if nombre == "laboratorio":
            if "tipo" in df.columns and df["tipo"].isna().any():
                _imputar_constante(
                    df, "tipo", _moda_valida(df["tipo"], ("marca", "generico"), "generico"), resumen
                )
        elif nombre == "sucursal":
            df = _imputar_sucursal(df, trabajo, resumen)
        elif nombre == "producto":
            df = _imputar_producto(df, trabajo, resumen)
        elif nombre == "cliente":
            df = _imputar_cliente(df, trabajo, resumen)
        elif nombre == "inventario":
            df = _imputar_serie_causal(df, ["producto_id", "sucursal_id"], "fecha", "existencias", resumen)
        elif nombre == "abastecimiento":
            df = _imputar_abastecimiento(df, trabajo, resumen)
        elif nombre == "venta":
            df = _imputar_venta(df, trabajo, resumen)
        elif nombre == "detalle_venta":
            df = _imputar_detalle_venta(df, trabajo, resumen)
        elif nombre == "reporte_epidemiologico":
            df = _imputar_serie_causal(df, ["region"], "semana_inicio", "casos_ira", resumen)
        elif nombre == "enfermedad":
            if "origen" in df.columns and df["origen"].isna().any():
                _imputar_constante(
                    df, "origen", _moda_valida(df["origen"], ("comun", "ficticia"), "comun"), resumen
                )
            if "gravedad" in df.columns and df["gravedad"].isna().any():
                _imputar_constante(
                    df,
                    "gravedad",
                    _moda_valida(df["gravedad"], ("leve", "moderada", "grave"), "moderada"),
                    resumen,
                )

        # Validaciones CHECK dependientes de nulidad definidas en el esquema oficial
        if nombre == "promocion" and {"producto_id", "categoria"}.issubset(df.columns):
            df, n = descartar_filas(
                df, df["producto_id"].isna() & df["categoria"].isna(), "promocion_sin_producto_ni_categoria", lista_desc
            )
            resumen.filas_descartadas += n
        elif nombre == "usuario_app" and {"rol", "cliente_id", "sucursal_id"}.issubset(df.columns):
            invalido = ((df["rol"] == "cliente") != df["cliente_id"].notna()) | (
                (df["rol"] == "farmaceutico") & df["sucursal_id"].isna()
            )
            df, n = descartar_filas(df, invalido, "regla_rol_usuario_app_incumplida", lista_desc)
            resumen.filas_descartadas += n

        # Descarte unificado de filas con nulos restantes en columnas NOT NULL del esquema
        definicion = DEFINICION_TABLAS.get(nombre)
        if definicion is not None:
            obligatorias = [c for c in definicion.columnas_no_nulas if c in df.columns]
            if obligatorias:
                df, n = descartar_filas(
                    df,
                    df[obligatorias].isna().any(axis=1),
                    f"nulo_en_columna_obligatoria_{nombre}",
                    lista_desc,
                )
                resumen.filas_descartadas += n

        df = convertir_enteros_nullable(df, nombre)
        if definicion is not None and not df.empty:
            for col_bool in definicion.columnas_booleanas:
                if col_bool in df.columns and df[col_bool].notna().all():
                    df[col_bool] = df[col_bool].astype(bool)
        resumen.nulos_permitidos_conservados = int(df.isna().sum().sum())
        trabajo[nombre] = df.reset_index(drop=True)
        if lista_desc:
            descartados_totales[nombre] = pd.concat(lista_desc, ignore_index=True)

    return trabajo, resumenes, descartados_totales
