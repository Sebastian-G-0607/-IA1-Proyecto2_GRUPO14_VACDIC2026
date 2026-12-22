"""Deteccion y tratamiento justificado de valores nulos por tabla y columna."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Mapping

import numpy as np
import pandas as pd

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


def _quitar_acentos_basico(texto: str) -> str:
    descompuesto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in descompuesto if not unicodedata.combining(c))


def _es_nulo_escalar(valor: Any) -> bool:
    if valor is None or valor is pd.NA:
        return True
    if isinstance(valor, (float, np.floating)) and np.isnan(valor):
        return True
    if isinstance(valor, pd.Timestamp) and pd.isna(valor):
        return True
    try:
        resultado = pd.isna(valor)
        if isinstance(resultado, (bool, np.bool_)):
            return bool(resultado)
    except (TypeError, ValueError):
        return False
    return False


def normalizar_sentinelas_nulos(df: pd.DataFrame) -> pd.DataFrame:
    """Convierte representaciones textuales vacias o sentinelas de nulo en valores NA reales."""
    salida = df.copy(deep=True)
    for col in salida.columns:
        if pd.api.types.is_object_dtype(salida[col]) or pd.api.types.is_string_dtype(salida[col]):
            def _limpiar_valor(v: Any) -> Any:
                if _es_nulo_escalar(v):
                    return None
                if isinstance(v, str):
                    limpio = v.strip()
                    if limpio.lower() in _SENTINELAS_NULO:
                        return None
                    return limpio
                return v

            salida[col] = salida[col].map(_limpiar_valor)
    return salida


def coercer_serie_booleana(serie: pd.Series) -> pd.Series:
    """Convierte representaciones booleanas comunes a bool/None sin perder nulos."""

    def _parsear(valor: Any) -> bool | None:
        if _es_nulo_escalar(valor):
            return None
        if isinstance(valor, (bool, np.bool_)):
            return bool(valor)
        if isinstance(valor, (int, np.integer)):
            if valor in (0, 1):
                return bool(valor)
            return None
        if isinstance(valor, (float, np.floating)):
            if valor in (0.0, 1.0):
                return bool(int(valor))
            return None
        texto = str(valor).strip().lower()
        if texto in _VALORES_VERDADERO:
            return True
        if texto in _VALORES_FALSO:
            return False
        return None

    return serie.map(_parsear)


def coercer_serie_numerica(serie: pd.Series) -> pd.Series:
    """Convierte valores numericos (incluyendo cadenas con simbolo monetario) a float/NaN."""

    def _limpiar_num(valor: Any) -> Any:
        if _es_nulo_escalar(valor):
            return np.nan
        if isinstance(valor, (int, float, np.number)) and not isinstance(valor, (bool, np.bool_)):
            return valor
        texto = _PATRON_MONEDA.sub("", str(valor).strip())
        if re.fullmatch(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?", texto):
            texto = texto.replace(",", "")
        elif re.fullmatch(r"-?\d+,\d{1,2}", texto):
            texto = texto.replace(",", ".")
        return texto

    return pd.to_numeric(serie.map(_limpiar_num), errors="coerce")


def _parsear_serie_fechas_aux(serie: pd.Series, solo_fecha: bool = False) -> pd.Series:
    return pd.Series(
        [parsear_valor_fecha(v, solo_fecha=solo_fecha)[0] for v in serie],
        index=serie.index,
        dtype="datetime64[ns]",
    )


def _moda_valida(serie: pd.Series, permitidos: tuple[str, ...] | None = None, respaldo: str = "") -> str:
    validos = serie.dropna().astype(str).str.strip()
    if permitidos is not None:
        validos = validos[validos.isin(permitidos)]
    if not validos.empty:
        return str(validos.mode().iloc[0])
    return respaldo


def _registrar_imputacion(resumen: ResumenNulosTabla, columna: str, cantidad: int) -> None:
    if cantidad > 0:
        resumen.nulos_imputados_por_columna[columna] = (
            resumen.nulos_imputados_por_columna.get(columna, 0) + int(cantidad)
        )


def _descartar_filas(
    df: pd.DataFrame,
    mascara_descartar: pd.Series,
    motivo: str,
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if not mascara_descartar.any():
        return df
    eliminadas = df.loc[mascara_descartar].copy()
    eliminadas["_motivo_descarte"] = motivo
    descartados.append(eliminadas)
    resumen.filas_descartadas += int(mascara_descartar.sum())
    return df.loc[~mascara_descartar].copy()


def _normalizar_categorico(serie: pd.Series, mapa: Mapping[str, str], permitidos: tuple[str, ...]) -> pd.Series:
    def _conv(valor: Any) -> str | None:
        if _es_nulo_escalar(valor):
            return None
        clave = _quitar_acentos_basico(str(valor).strip().lower())
        if clave in mapa:
            return mapa[clave]
        if clave in permitidos:
            return clave
        return None

    return serie.map(_conv)


def _aplicar_tipos_basicos(df: pd.DataFrame, nombre_tabla: str) -> pd.DataFrame:
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None:
        return df
    salida = df.copy()
    for col in definicion.columnas_enteras:
        if col in salida.columns:
            salida[col] = coercer_serie_numerica(salida[col])
    for col in definicion.columnas_decimales:
        if col in salida.columns:
            salida[col] = coercer_serie_numerica(salida[col])
    for col in definicion.columnas_booleanas:
        if col in salida.columns:
            salida[col] = coercer_serie_booleana(salida[col])
    return salida


def _convertir_enteros_nullable(df: pd.DataFrame, nombre_tabla: str) -> pd.DataFrame:
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None:
        return df
    salida = df.copy()
    for col in definicion.columnas_enteras:
        if col not in salida.columns:
            continue
        numerica = pd.to_numeric(salida[col], errors="coerce")
        es_entero_valido = numerica.isna() | (np.floor(numerica) == numerica)
        if es_entero_valido.all():
            salida[col] = numerica.astype("Int64")
    return salida


def _tratar_laboratorio(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "tipo" in df.columns:
        df["tipo"] = _normalizar_categorico(
            df["tipo"],
            {"marca": "marca", "generico": "generico", "gen": "generico"},
            ("marca", "generico"),
        )
        nulos_tipo = df["tipo"].isna()
        if nulos_tipo.any():
            valor = _moda_valida(df["tipo"], ("marca", "generico"), respaldo="generico")
            df.loc[nulos_tipo, "tipo"] = valor
            _registrar_imputacion(resumen, "tipo", int(nulos_tipo.sum()))

    obligatorias = [c for c in ("laboratorio_id", "nombre") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_laboratorio",
            resumen,
            descartados,
        )
    return df


def _tratar_sucursal(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "estado" in df.columns:
        df["estado"] = _normalizar_categorico(
            df["estado"],
            {"abierta": "abierta", "activa": "abierta", "cerrada": "cerrada", "inactiva": "cerrada"},
            ("abierta", "cerrada"),
        )
        nulos_estado = df["estado"].isna()
        if nulos_estado.any():
            df.loc[nulos_estado, "estado"] = "abierta"
            _registrar_imputacion(resumen, "estado", int(nulos_estado.sum()))

    if "region" in df.columns:
        nulos_region = df["region"].isna()
        if nulos_region.any():
            df.loc[nulos_region, "region"] = _moda_valida(df["region"], respaldo="Sin especificar")
            _registrar_imputacion(resumen, "region", int(nulos_region.sum()))

    if "fecha_apertura" in df.columns and df["fecha_apertura"].isna().any() and "sucursal_id" in df.columns:
        fechas_min: dict[Any, Any] = {}
        for tabla_ref, col_fecha in (("venta", "fecha"), ("inventario", "fecha")):
            if tabla_ref in tablas and {"sucursal_id", col_fecha}.issubset(tablas[tabla_ref].columns):
                ref_df = tablas[tabla_ref][["sucursal_id", col_fecha]].dropna()
                if not ref_df.empty:
                    fechas_parseadas = _parsear_serie_fechas_aux(ref_df[col_fecha], solo_fecha=False)
                    ref_df = ref_df.assign(_f=fechas_parseadas).dropna(subset=["_f"])
                    for suc_id, min_f in ref_df.groupby("sucursal_id")["_f"].min().items():
                        if suc_id not in fechas_min or min_f < fechas_min[suc_id]:
                            fechas_min[suc_id] = min_f
        imputadas = 0
        for idx in df.index[df["fecha_apertura"].isna()]:
            suc_id = df.at[idx, "sucursal_id"]
            if suc_id in fechas_min:
                df.at[idx, "fecha_apertura"] = fechas_min[suc_id].strftime("%Y-%m-%d")
                imputadas += 1
        _registrar_imputacion(resumen, "fecha_apertura", imputadas)

    obligatorias = [c for c in ("sucursal_id", "nombre", "fecha_apertura") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_sucursal",
            resumen,
            descartados,
        )
    return df


def _tratar_producto(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "principio_activo" in df.columns:
        nulos = df["principio_activo"].isna()
        if nulos.any():
            df.loc[nulos, "principio_activo"] = "no aplica"
            _registrar_imputacion(resumen, "principio_activo", int(nulos.sum()))

    if "presentacion" in df.columns:
        nulos = df["presentacion"].isna()
        if nulos.any():
            df.loc[nulos, "presentacion"] = "sin especificar"
            _registrar_imputacion(resumen, "presentacion", int(nulos.sum()))

    if "categoria" in df.columns:
        nulos = df["categoria"].isna()
        if nulos.any():
            imputadas = 0
            mapa_principio: dict[str, str] = {}
            if "principio_activo" in df.columns:
                validos = df.dropna(subset=["categoria", "principio_activo"])
                for princ, grupo in validos.groupby("principio_activo"):
                    if str(princ).lower() != "no aplica":
                        mapa_principio[str(princ)] = str(grupo["categoria"].mode().iloc[0])
            for idx in df.index[nulos]:
                princ = str(df.at[idx, "principio_activo"]) if "principio_activo" in df.columns else ""
                df.at[idx, "categoria"] = mapa_principio.get(princ, "sin categoria")
                imputadas += 1
            _registrar_imputacion(resumen, "categoria", imputadas)

    if "requiere_receta" in df.columns:
        nulos = df["requiere_receta"].isna()
        if nulos.any():
            df.loc[nulos, "requiere_receta"] = False
            _registrar_imputacion(resumen, "requiere_receta", int(nulos.sum()))

    if "precio_venta" in df.columns and df["precio_venta"].isna().any():
        precios_detalle: dict[Any, float] = {}
        if "detalle_venta" in tablas and {"producto_id", "precio_unitario"}.issubset(
            tablas["detalle_venta"].columns
        ):
            det = tablas["detalle_venta"][["producto_id", "precio_unitario"]].copy()
            det["precio_unitario"] = coercer_serie_numerica(det["precio_unitario"])
            det = det[(det["precio_unitario"] > 0) & det["producto_id"].notna()]
            if not det.empty:
                precios_detalle = det.groupby("producto_id")["precio_unitario"].median().to_dict()

        validos_precio = df[df["precio_venta"] > 0]
        mediana_cat = (
            validos_precio.groupby("categoria")["precio_venta"].median().to_dict()
            if "categoria" in df.columns and not validos_precio.empty
            else {}
        )
        mediana_global = (
            float(validos_precio["precio_venta"].median()) if not validos_precio.empty else np.nan
        )

        imputadas = 0
        for idx in df.index[df["precio_venta"].isna()]:
            prod_id = df.at[idx, "producto_id"] if "producto_id" in df.columns else None
            cat = df.at[idx, "categoria"] if "categoria" in df.columns else None
            candidato = precios_detalle.get(prod_id)
            if candidato is None or pd.isna(candidato):
                candidato = mediana_cat.get(cat)
            if candidato is None or pd.isna(candidato):
                candidato = mediana_global
            if candidato is not None and not pd.isna(candidato) and float(candidato) > 0:
                df.at[idx, "precio_venta"] = round(float(candidato), 2)
                imputadas += 1
        _registrar_imputacion(resumen, "precio_venta", imputadas)

    if "costo" in df.columns and df["costo"].isna().any():
        validos_ratio = df[(df["costo"] > 0) & (df["precio_venta"] > 0)].copy()
        ratio_cat: dict[Any, float] = {}
        ratio_global = np.nan
        if not validos_ratio.empty:
            validos_ratio["_ratio"] = validos_ratio["costo"] / validos_ratio["precio_venta"]
            if "categoria" in validos_ratio.columns:
                ratio_cat = validos_ratio.groupby("categoria")["_ratio"].median().to_dict()
            ratio_global = float(validos_ratio["_ratio"].median())

        mediana_costo_global = (
            float(df.loc[df["costo"] > 0, "costo"].median())
            if (df["costo"] > 0).any()
            else np.nan
        )

        imputadas = 0
        for idx in df.index[df["costo"].isna()]:
            precio = df.at[idx, "precio_venta"] if "precio_venta" in df.columns else np.nan
            cat = df.at[idx, "categoria"] if "categoria" in df.columns else None
            ratio = ratio_cat.get(cat, ratio_global)
            candidato = np.nan
            if not pd.isna(precio) and float(precio) > 0 and not pd.isna(ratio) and float(ratio) > 0:
                candidato = round(float(precio) * float(ratio), 2)
            elif not pd.isna(mediana_costo_global) and mediana_costo_global > 0:
                candidato = round(mediana_costo_global, 2)
            if not pd.isna(candidato) and candidato > 0:
                df.at[idx, "costo"] = candidato
                imputadas += 1
        _registrar_imputacion(resumen, "costo", imputadas)

    obligatorias = [
        c
        for c in ("producto_id", "nombre", "laboratorio_id", "precio_venta", "costo")
        if c in df.columns
    ]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_producto",
            resumen,
            descartados,
        )
    return df


def _tratar_cliente(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "genero" in df.columns:
        df["genero"] = _normalizar_categorico(
            df["genero"],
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
        )

    if "afiliado_lealtad" in df.columns:
        nulos = df["afiliado_lealtad"].isna()
        if nulos.any():
            df.loc[nulos, "afiliado_lealtad"] = False
            _registrar_imputacion(resumen, "afiliado_lealtad", int(nulos.sum()))

    if "correo" in df.columns:
        df["correo"] = df["correo"].map(
            lambda v: None if _es_nulo_escalar(v) else str(v).strip().lower()
        )

    if "fecha_registro" in df.columns and df["fecha_registro"].isna().any():
        primera_venta: dict[Any, pd.Timestamp] = {}
        if "venta" in tablas and {"cliente_id", "fecha"}.issubset(tablas["venta"].columns):
            v_ref = tablas["venta"][["cliente_id", "fecha"]].dropna()
            if not v_ref.empty:
                v_ref = v_ref.assign(
                    _cid=coercer_serie_numerica(v_ref["cliente_id"]),
                    _f=_parsear_serie_fechas_aux(v_ref["fecha"], solo_fecha=False),
                ).dropna(subset=["_cid", "_f"])
                primera_venta = v_ref.groupby("_cid")["_f"].min().to_dict()

        fechas_reg_validas = _parsear_serie_fechas_aux(df["fecha_registro"], solo_fecha=True).dropna()
        mediana_reg = (
            pd.Timestamp(fechas_reg_validas.median()) if not fechas_reg_validas.empty else None
        )

        imputadas = 0
        for idx in df.index[df["fecha_registro"].isna()]:
            cid = df.at[idx, "cliente_id"] if "cliente_id" in df.columns else None
            candidata = primera_venta.get(cid, mediana_reg)
            if candidata is not None and not pd.isna(candidata):
                if "fecha_nacimiento" in df.columns and not _es_nulo_escalar(
                    df.at[idx, "fecha_nacimiento"]
                ):
                    nac, _, _ = parsear_valor_fecha(df.at[idx, "fecha_nacimiento"], solo_fecha=True)
                    if nac is not None and candidata < nac:
                        candidata = nac
                df.at[idx, "fecha_registro"] = candidata.strftime("%Y-%m-%d")
                imputadas += 1
        _registrar_imputacion(resumen, "fecha_registro", imputadas)

    obligatorias = [c for c in ("cliente_id", "nombre", "fecha_registro") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_cliente",
            resumen,
            descartados,
        )
    return df


def _tratar_inventario(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    obligatorias_base = [
        c for c in ("inventario_id", "producto_id", "sucursal_id", "fecha") if c in df.columns
    ]
    if obligatorias_base:
        df = _descartar_filas(
            df,
            df[obligatorias_base].isna().any(axis=1),
            "nulo_en_columna_obligatoria_inventario",
            resumen,
            descartados,
        )

    if "existencias" in df.columns and df["existencias"].isna().any():
        nulos_antes = int(df["existencias"].isna().sum())
        if {"producto_id", "sucursal_id", "fecha"}.issubset(df.columns):
            df = df.copy()
            df["_fecha_ord"] = _parsear_serie_fechas_aux(df["fecha"], solo_fecha=True)
            df = df.sort_values(["producto_id", "sucursal_id", "_fecha_ord"], kind="mergesort")
            df["existencias"] = df.groupby(["producto_id", "sucursal_id"])["existencias"].transform(
                lambda s: s.interpolate(method="linear").ffill().bfill()
            )
            df = df.drop(columns=["_fecha_ord"])
        restantes = df["existencias"].isna()
        if restantes.any():
            mediana = df["existencias"].median()
            valor_respaldo = max(0.0, float(mediana)) if not pd.isna(mediana) else 0.0
            df.loc[restantes, "existencias"] = valor_respaldo
        df["existencias"] = df["existencias"].round().clip(lower=0)
        nulos_despues = int(df["existencias"].isna().sum())
        _registrar_imputacion(resumen, "existencias", nulos_antes - nulos_despues)

    return df


def _tratar_abastecimiento(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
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

    if "estado" in df.columns:
        df["estado"] = _normalizar_categorico(
            df["estado"],
            {
                "entregado": "entregado",
                "completo": "entregado",
                "parcial": "parcial",
                "no_surtido": "no_surtido",
                "no surtido": "no_surtido",
                "cancelado": "no_surtido",
            },
            ("entregado", "parcial", "no_surtido"),
        )
        nulos_estado = df["estado"].isna()
        if nulos_estado.any():
            imputadas = 0
            for idx in df.index[nulos_estado]:
                ped = df.at[idx, "cantidad_pedida"] if "cantidad_pedida" in df.columns else np.nan
                ent = (
                    df.at[idx, "cantidad_entregada"]
                    if "cantidad_entregada" in df.columns
                    else np.nan
                )
                f_ent = df.at[idx, "fecha_entrega"] if "fecha_entrega" in df.columns else None
                if not pd.isna(ent):
                    if float(ent) <= 0:
                        df.at[idx, "estado"] = "no_surtido"
                    elif not pd.isna(ped) and float(ent) >= float(ped):
                        df.at[idx, "estado"] = "entregado"
                    else:
                        df.at[idx, "estado"] = "parcial"
                elif _es_nulo_escalar(f_ent):
                    df.at[idx, "estado"] = "no_surtido"
                else:
                    df.at[idx, "estado"] = "entregado"
                imputadas += 1
            _registrar_imputacion(resumen, "estado", imputadas)

    if "cantidad_entregada" in df.columns and df["cantidad_entregada"].isna().any():
        imputadas = 0
        for idx in df.index[df["cantidad_entregada"].isna()]:
            est = df.at[idx, "estado"] if "estado" in df.columns else None
            ped = df.at[idx, "cantidad_pedida"] if "cantidad_pedida" in df.columns else np.nan
            if est == "entregado" and not pd.isna(ped) and float(ped) > 0:
                df.at[idx, "cantidad_entregada"] = float(ped)
            else:
                df.at[idx, "cantidad_entregada"] = 0.0
            imputadas += 1
        _registrar_imputacion(resumen, "cantidad_entregada", imputadas)

    obligatorias = [
        c
        for c in (
            "abastecimiento_id",
            "laboratorio_id",
            "producto_id",
            "sucursal_id",
            "fecha_pedido",
            "cantidad_pedida",
            "cantidad_entregada",
            "estado",
        )
        if c in df.columns
    ]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_abastecimiento",
            resumen,
            descartados,
        )
    return df


def _tratar_venta(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "total" in df.columns and df["total"].isna().any():
        totales_calculados: dict[Any, float] = {}
        if "detalle_venta" in tablas and {
            "venta_id",
            "cantidad",
            "precio_unitario",
        }.issubset(tablas["detalle_venta"].columns):
            det = tablas["detalle_venta"].copy()
            det["cantidad"] = coercer_serie_numerica(det["cantidad"])
            det["precio_unitario"] = coercer_serie_numerica(det["precio_unitario"])
            if "descuento" in det.columns:
                det["descuento"] = coercer_serie_numerica(det["descuento"]).fillna(0.0)
            else:
                det["descuento"] = 0.0
            det = det.dropna(subset=["venta_id", "cantidad", "precio_unitario"])
            if not det.empty:
                det["_sub"] = (
                    det["cantidad"] * det["precio_unitario"] * (1.0 - det["descuento"] / 100.0)
                )
                totales_calculados = det.groupby("venta_id")["_sub"].sum().round(2).to_dict()

        imputadas = 0
        for idx in df.index[df["total"].isna()]:
            vid = df.at[idx, "venta_id"] if "venta_id" in df.columns else None
            df.at[idx, "total"] = totales_calculados.get(vid, 0.0)
            imputadas += 1
        _registrar_imputacion(resumen, "total", imputadas)

    obligatorias = [c for c in ("venta_id", "fecha", "sucursal_id", "total") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_venta",
            resumen,
            descartados,
        )
    return df


def _tratar_detalle_venta(
    df: pd.DataFrame,
    tablas: Mapping[str, pd.DataFrame],
    resumen: ResumenNulosTabla,
    descartados: list[pd.DataFrame],
) -> pd.DataFrame:
    if "descuento" in df.columns and df["descuento"].isna().any():
        nulos = df["descuento"].isna()
        df.loc[nulos, "descuento"] = 0.0
        _registrar_imputacion(resumen, "descuento", int(nulos.sum()))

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

    obligatorias = [
        c
        for c in ("detalle_id", "venta_id", "producto_id", "cantidad", "precio_unitario", "descuento")
        if c in df.columns
    ]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_detalle_venta",
            resumen,
            descartados,
        )
    return df


def _tratar_evento_sucursal(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "tipo" in df.columns:
        df["tipo"] = _normalizar_categorico(
            df["tipo"],
            {
                "apertura": "apertura",
                "cierre_temporal": "cierre_temporal",
                "cierre temporal": "cierre_temporal",
                "remodelacion": "remodelacion",
                "cambio_horario": "cambio_horario",
                "cambio horario": "cambio_horario",
            },
            ("apertura", "cierre_temporal", "remodelacion", "cambio_horario"),
        )
    obligatorias = [c for c in ("evento_id", "sucursal_id", "tipo", "fecha_inicio") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_evento_sucursal",
            resumen,
            descartados,
        )
    return df


def _tratar_promocion(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    obligatorias = [
        c
        for c in ("promocion_id", "nombre", "fecha_inicio", "fecha_fin", "descuento_pct")
        if c in df.columns
    ]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_promocion",
            resumen,
            descartados,
        )
    if {"producto_id", "categoria"}.issubset(df.columns):
        sin_alcance = df["producto_id"].isna() & df["categoria"].isna()
        df = _descartar_filas(
            df,
            sin_alcance,
            "promocion_sin_producto_ni_categoria",
            resumen,
            descartados,
        )
    return df


def _tratar_reporte_epidemiologico(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    obligatorias_base = [
        c for c in ("reporte_id", "region", "semana_inicio") if c in df.columns
    ]
    if obligatorias_base:
        df = _descartar_filas(
            df,
            df[obligatorias_base].isna().any(axis=1),
            "nulo_en_columna_obligatoria_reporte_epidemiologico",
            resumen,
            descartados,
        )

    if "casos_ira" in df.columns and df["casos_ira"].isna().any():
        nulos_antes = int(df["casos_ira"].isna().sum())
        if {"region", "semana_inicio"}.issubset(df.columns):
            df = df.copy()
            df["_sem_ord"] = _parsear_serie_fechas_aux(df["semana_inicio"], solo_fecha=True)
            df = df.sort_values(["region", "_sem_ord"], kind="mergesort")
            df["casos_ira"] = df.groupby("region")["casos_ira"].transform(
                lambda s: s.interpolate(method="linear").ffill().bfill()
            )
            df = df.drop(columns=["_sem_ord"])
        restantes = df["casos_ira"].isna()
        if restantes.any():
            mediana = df["casos_ira"].median()
            if not pd.isna(mediana):
                df.loc[restantes, "casos_ira"] = max(0.0, float(mediana))
        nulos_despues = int(df["casos_ira"].isna().sum())
        _registrar_imputacion(resumen, "casos_ira", nulos_antes - nulos_despues)
        df = _descartar_filas(
            df,
            df["casos_ira"].isna(),
            "casos_ira_no_imputable",
            resumen,
            descartados,
        )
        df["casos_ira"] = df["casos_ira"].round().clip(lower=0)
    return df


def _tratar_enfermedad(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "origen" in df.columns:
        df["origen"] = _normalizar_categorico(
            df["origen"], {"comun": "comun", "ficticia": "ficticia"}, ("comun", "ficticia")
        )
        nulos = df["origen"].isna()
        if nulos.any():
            df.loc[nulos, "origen"] = _moda_valida(df["origen"], ("comun", "ficticia"), "comun")
            _registrar_imputacion(resumen, "origen", int(nulos.sum()))

    if "gravedad" in df.columns:
        df["gravedad"] = _normalizar_categorico(
            df["gravedad"],
            {"leve": "leve", "moderada": "moderada", "grave": "grave"},
            ("leve", "moderada", "grave"),
        )
        nulos = df["gravedad"].isna()
        if nulos.any():
            df.loc[nulos, "gravedad"] = _moda_valida(
                df["gravedad"], ("leve", "moderada", "grave"), "moderada"
            )
            _registrar_imputacion(resumen, "gravedad", int(nulos.sum()))

    obligatorias = [c for c in ("enfermedad_id", "nombre", "sintomas") if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_enfermedad",
            resumen,
            descartados,
        )
    return df


def _tratar_usuario_app(
    df: pd.DataFrame, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    if "rol" in df.columns:
        df["rol"] = _normalizar_categorico(
            df["rol"],
            {"cliente": "cliente", "farmaceutico": "farmaceutico", "gerente": "gerente"},
            ("cliente", "farmaceutico", "gerente"),
        )
    obligatorias = [
        c for c in ("usuario_id", "usuario", "hash_contrasena", "rol") if c in df.columns
    ]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            "nulo_en_columna_obligatoria_usuario_app",
            resumen,
            descartados,
        )
    if {"rol", "cliente_id", "sucursal_id"}.issubset(df.columns):
        cliente_invalido = (df["rol"] == "cliente") != df["cliente_id"].notna()
        farmaceutico_invalido = (df["rol"] == "farmaceutico") & df["sucursal_id"].isna()
        df = _descartar_filas(
            df,
            cliente_invalido | farmaceutico_invalido,
            "regla_rol_usuario_app_incumplida",
            resumen,
            descartados,
        )
    return df


def _tratar_tabla_generica(
    df: pd.DataFrame, nombre_tabla: str, resumen: ResumenNulosTabla, descartados: list[pd.DataFrame]
) -> pd.DataFrame:
    definicion = DEFINICION_TABLAS.get(nombre_tabla)
    if definicion is None:
        return df
    obligatorias = [c for c in definicion.columnas_no_nulas if c in df.columns]
    if obligatorias:
        df = _descartar_filas(
            df,
            df[obligatorias].isna().any(axis=1),
            f"nulo_en_columna_obligatoria_{nombre_tabla}",
            resumen,
            descartados,
        )
    return df


def tratar_nulos_tablas(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, ResumenNulosTabla], dict[str, pd.DataFrame]]:
    """Detecta valores nulos y aplica reglas justificadas de imputacion o descarte por tabla."""
    _ = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenNulosTabla] = {}
    descartados_totales: dict[str, pd.DataFrame] = {}

    for nombre in list(trabajo.keys()):
        df = normalizar_sentinelas_nulos(trabajo[nombre])
        df = _aplicar_tipos_basicos(df, nombre)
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

        if nombre == "laboratorio":
            df = _tratar_laboratorio(df, resumen, lista_desc)
        elif nombre == "sucursal":
            df = _tratar_sucursal(df, trabajo, resumen, lista_desc)
        elif nombre == "producto":
            df = _tratar_producto(df, trabajo, resumen, lista_desc)
        elif nombre == "cliente":
            df = _tratar_cliente(df, trabajo, resumen, lista_desc)
        elif nombre == "inventario":
            df = _tratar_inventario(df, resumen, lista_desc)
        elif nombre == "abastecimiento":
            df = _tratar_abastecimiento(df, trabajo, resumen, lista_desc)
        elif nombre == "venta":
            df = _tratar_venta(df, trabajo, resumen, lista_desc)
        elif nombre == "detalle_venta":
            df = _tratar_detalle_venta(df, trabajo, resumen, lista_desc)
        elif nombre == "evento_sucursal":
            df = _tratar_evento_sucursal(df, resumen, lista_desc)
        elif nombre == "promocion":
            df = _tratar_promocion(df, resumen, lista_desc)
        elif nombre == "reporte_epidemiologico":
            df = _tratar_reporte_epidemiologico(df, resumen, lista_desc)
        elif nombre == "enfermedad":
            df = _tratar_enfermedad(df, resumen, lista_desc)
        elif nombre == "usuario_app":
            df = _tratar_usuario_app(df, resumen, lista_desc)
        else:
            df = _tratar_tabla_generica(df, nombre, resumen, lista_desc)

        df = _convertir_enteros_nullable(df, nombre)
        resumen.nulos_permitidos_conservados = int(df.isna().sum().sum())
        trabajo[nombre] = df.reset_index(drop=True)
        if lista_desc:
            descartados_totales[nombre] = pd.concat(lista_desc, ignore_index=True)

    return trabajo, resumenes, descartados_totales
