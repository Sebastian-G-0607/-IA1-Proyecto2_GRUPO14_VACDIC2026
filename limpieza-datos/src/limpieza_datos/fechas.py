"""Estandarizacion de formatos de fecha y deteccion de fechas invalidas o imposibles."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Mapping

import pandas as pd

from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.esquema import DEFINICION_TABLAS

_PATRON_ISO_FECHA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_PATRON_ISO_TS = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?$")
_PATRON_ISO_T_O_TZ = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(?:Z|[+-]\d{2}:?\d{2})?$"
)
_PATRON_DMY = re.compile(
    r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{4})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?$"
)
_PATRON_YMD_SEP = re.compile(
    r"^(\d{4})[/\.](\d{1,2})[/\.](\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?$"
)
_PATRON_COMPACTO = re.compile(r"^(\d{4})(\d{2})(\d{2})$")
_PATRON_TEXTO_ES = re.compile(
    r"^(\d{1,2})(?:\s+de\s+|[\s\-/]+)([a-z]{3,12})(?:\s+de\s+|[\s\-/]+)(\d{4})$"
)

_MESES_ES: dict[str, int] = {
    "ene": 1,
    "enero": 1,
    "feb": 2,
    "febrero": 2,
    "mar": 3,
    "marzo": 3,
    "abr": 4,
    "abril": 4,
    "may": 5,
    "mayo": 5,
    "jun": 6,
    "junio": 6,
    "jul": 7,
    "julio": 7,
    "ago": 8,
    "agosto": 8,
    "sep": 9,
    "sept": 9,
    "septiembre": 9,
    "setiembre": 9,
    "oct": 10,
    "octubre": 10,
    "nov": 11,
    "noviembre": 11,
    "dic": 12,
    "diciembre": 12,
}


@dataclass(slots=True)
class ResumenFechasTabla:
    """Metricas de estandarizacion y rechazo de fechas por tabla."""

    fechas_corregidas_por_columna: dict[str, int] = field(default_factory=dict)
    fechas_rechazadas_por_columna: dict[str, int] = field(default_factory=dict)
    filas_descartadas: int = 0

    @property
    def fechas_corregidas_total(self) -> int:
        return sum(self.fechas_corregidas_por_columna.values())

    @property
    def fechas_rechazadas_total(self) -> int:
        return sum(self.fechas_rechazadas_por_columna.values())


def _sin_acentos(texto: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)
    )


def _registrar_metrica(mapa: dict[str, int], columna: str, cantidad: int = 1) -> None:
    if cantidad > 0:
        mapa[columna] = mapa.get(columna, 0) + int(cantidad)


def _construir_timestamp(
    anio: int,
    mes: int,
    dia: int,
    hora: int = 0,
    minuto: int = 0,
    segundo: int = 0,
    microsegundo: int = 0,
    solo_fecha: bool = True,
) -> pd.Timestamp | None:
    try:
        dt = datetime(anio, mes, dia, hora, minuto, segundo, microsegundo)
    except ValueError:
        return None
    if solo_fecha:
        return pd.Timestamp(dt.year, dt.month, dt.day)
    return pd.Timestamp(dt)


def parsear_valor_fecha(valor: Any, solo_fecha: bool = True) -> tuple[pd.Timestamp | None, bool, bool]:
    """Parsea un valor de fecha/timestamp.

    Devuelve ``(timestamp, fue_corregida, fue_rechazada)``.
    Los valores nulos devuelven ``(None, False, False)``.
    """
    if valor is None or valor is pd.NA:
        return None, False, False
    try:
        if pd.isna(valor):
            return None, False, False
    except (TypeError, ValueError):
        pass

    if isinstance(valor, pd.Timestamp):
        if pd.isna(valor):
            return None, False, False
        ts = valor.tz_localize(None) if valor.tzinfo is not None else valor
        corregida = valor.tzinfo is not None
        if solo_fecha and (ts.hour or ts.minute or ts.second or ts.microsecond):
            return pd.Timestamp(ts.year, ts.month, ts.day), True, False
        return ts, corregida, False

    if isinstance(valor, datetime):
        ts = pd.Timestamp(valor)
        ts = ts.tz_localize(None) if ts.tzinfo is not None else ts
        if solo_fecha and (ts.hour or ts.minute or ts.second or ts.microsecond):
            return pd.Timestamp(ts.year, ts.month, ts.day), True, False
        return ts, valor.tzinfo is not None, False

    if isinstance(valor, date):
        return pd.Timestamp(valor.year, valor.month, valor.day), False, False

    texto_orig = str(valor)
    texto = texto_orig.strip()
    if not texto:
        return None, False, False
    tiene_espacios_extra = texto != texto_orig

    if solo_fecha and _PATRON_ISO_FECHA.fullmatch(texto):
        anio, mes, dia = (int(p) for p in texto.split("-"))
        ts = _construir_timestamp(anio, mes, dia, solo_fecha=True)
        if ts is None:
            return None, False, True
        return ts, tiene_espacios_extra, False

    if not solo_fecha and _PATRON_ISO_TS.fullmatch(texto):
        fecha_str, hora_str = texto.split(" ")
        anio, mes, dia = (int(p) for p in fecha_str.split("-"))
        if "." in hora_str:
            hms, frac = hora_str.split(".", 1)
            micro = int(frac[:6].ljust(6, "0"))
        else:
            hms = hora_str
            micro = 0
        hora, minuto, segundo = (int(p) for p in hms.split(":"))
        ts = _construir_timestamp(anio, mes, dia, hora, minuto, segundo, micro, solo_fecha=False)
        if ts is None:
            return None, False, True
        return ts, tiene_espacios_extra, False

    if not solo_fecha and _PATRON_ISO_FECHA.fullmatch(texto):
        anio, mes, dia = (int(p) for p in texto.split("-"))
        ts = _construir_timestamp(anio, mes, dia, solo_fecha=False)
        if ts is None:
            return None, False, True
        return ts, True, False

    m_iso = _PATRON_ISO_T_O_TZ.fullmatch(texto)
    if m_iso:
        anio, mes, dia = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        hora, minuto = int(m_iso.group(4)), int(m_iso.group(5))
        segundo = int(m_iso.group(6) or 0)
        micro = int((m_iso.group(7) or "0")[:6].ljust(6, "0"))
        ts = _construir_timestamp(
            anio, mes, dia, hora, minuto, segundo, micro, solo_fecha=solo_fecha
        )
        if ts is None:
            return None, False, True
        return ts, True, False

    m_ymd = _PATRON_YMD_SEP.fullmatch(texto)
    if m_ymd:
        anio, mes, dia = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        hora = int(m_ymd.group(4) or 0)
        minuto = int(m_ymd.group(5) or 0)
        segundo = int(m_ymd.group(6) or 0)
        micro = int((m_ymd.group(7) or "0")[:6].ljust(6, "0"))
        ts = _construir_timestamp(
            anio, mes, dia, hora, minuto, segundo, micro, solo_fecha=solo_fecha
        )
        if ts is None:
            return None, False, True
        return ts, True, False

    m_dmy = _PATRON_DMY.fullmatch(texto)
    if m_dmy:
        p1, p2, anio = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        hora = int(m_dmy.group(4) or 0)
        minuto = int(m_dmy.group(5) or 0)
        segundo = int(m_dmy.group(6) or 0)
        micro = int((m_dmy.group(7) or "0")[:6].ljust(6, "0"))
        if p1 <= 12 and p2 > 12:
            mes, dia = p1, p2
        else:
            dia, mes = p1, p2
        ts = _construir_timestamp(
            anio, mes, dia, hora, minuto, segundo, micro, solo_fecha=solo_fecha
        )
        if ts is None:
            return None, False, True
        return ts, True, False

    m_comp = _PATRON_COMPACTO.fullmatch(texto)
    if m_comp:
        ts = _construir_timestamp(
            int(m_comp.group(1)), int(m_comp.group(2)), int(m_comp.group(3)), solo_fecha=solo_fecha
        )
        if ts is None:
            return None, False, True
        return ts, True, False

    m_es = _PATRON_TEXTO_ES.fullmatch(_sin_acentos(texto.lower()))
    if m_es:
        dia = int(m_es.group(1))
        mes_txt = m_es.group(2)
        anio = int(m_es.group(3))
        mes = _MESES_ES.get(mes_txt)
        if mes is not None:
            ts = _construir_timestamp(anio, mes, dia, solo_fecha=solo_fecha)
            if ts is not None:
                return ts, True, False

    return None, False, True


def _es_fecha_en_rango(
    ts: pd.Timestamp,
    nombre_tabla: str,
    columna: str,
    cfg: ConfiguracionLimpieza,
) -> bool:
    if nombre_tabla == "cliente" and columna == "fecha_nacimiento":
        limite_sup = cfg.fecha_maxima_nacimiento or date.today()
        if ts.year < cfg.anio_minimo_nacimiento:
            return False
        if ts.date() > limite_sup:
            return False
        edad = (limite_sup - ts.date()).days / 365.25
        return 0 <= edad <= cfg.edad_maxima_cliente

    return cfg.anio_minimo_operativo <= ts.year <= cfg.anio_maximo_operativo


def estandarizar_fechas_tablas(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[dict[str, pd.DataFrame], dict[str, ResumenFechasTabla], dict[str, pd.DataFrame]]:
    """Estandariza columnas de fecha/timestamp y valida rangos y coherencia temporal."""
    cfg = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenFechasTabla] = {}
    descartados_totales: dict[str, pd.DataFrame] = {}

    for nombre, df in trabajo.items():
        resumen = ResumenFechasTabla()
        resumenes[nombre] = resumen
        definicion = DEFINICION_TABLAS.get(nombre)
        if definicion is None or df.empty:
            continue

        lista_desc: list[pd.DataFrame] = []
        cols_fecha_info = [(c, True) for c in definicion.columnas_fecha if c in df.columns] + [
            (c, False) for c in definicion.columnas_timestamp if c in df.columns
        ]

        if not cols_fecha_info:
            continue

        df = df.copy()
        for col, solo_fecha in cols_fecha_info:
            valores_limpios: list[pd.Timestamp | pd.NaT] = []
            corregidas = 0
            rechazadas = 0

            for val in df[col]:
                ts, fue_corr, fue_rech = parsear_valor_fecha(val, solo_fecha=solo_fecha)
                if fue_rech:
                    valores_limpios.append(pd.NaT)
                    rechazadas += 1
                elif ts is None:
                    valores_limpios.append(pd.NaT)
                elif not _es_fecha_en_rango(ts, nombre, col, cfg):
                    valores_limpios.append(pd.NaT)
                    rechazadas += 1
                else:
                    valores_limpios.append(ts)
                    if fue_corr:
                        corregidas += 1

            df[col] = pd.Series(valores_limpios, index=df.index, dtype="datetime64[ns]")
            _registrar_metrica(resumen.fechas_corregidas_por_columna, col, corregidas)
            _registrar_metrica(resumen.fechas_rechazadas_por_columna, col, rechazadas)

        # Reglas de coherencia temporal entre columnas
        if nombre == "cliente" and {"fecha_nacimiento", "fecha_registro"}.issubset(df.columns):
            inv = df["fecha_nacimiento"].notna() & df["fecha_registro"].notna() & (
                df["fecha_nacimiento"] > df["fecha_registro"]
            )
            if inv.any():
                df.loc[inv, "fecha_nacimiento"] = pd.NaT
                _registrar_metrica(
                    resumen.fechas_rechazadas_por_columna, "fecha_nacimiento", int(inv.sum())
                )

        if nombre == "abastecimiento" and {"fecha_pedido", "fecha_entrega"}.issubset(df.columns):
            inv = df["fecha_entrega"].notna() & df["fecha_pedido"].notna() & (
                df["fecha_entrega"] < df["fecha_pedido"]
            )
            if inv.any():
                df.loc[inv, "fecha_entrega"] = pd.NaT
                _registrar_metrica(
                    resumen.fechas_rechazadas_por_columna, "fecha_entrega", int(inv.sum())
                )

        if nombre == "evento_sucursal" and {"fecha_inicio", "fecha_fin"}.issubset(df.columns):
            inv = df["fecha_fin"].notna() & df["fecha_inicio"].notna() & (
                df["fecha_fin"] < df["fecha_inicio"]
            )
            if inv.any():
                df.loc[inv, "fecha_fin"] = pd.NaT
                _registrar_metrica(
                    resumen.fechas_rechazadas_por_columna, "fecha_fin", int(inv.sum())
                )

        if nombre == "promocion" and {"fecha_inicio", "fecha_fin"}.issubset(df.columns):
            inv = df["fecha_inicio"].notna() & df["fecha_fin"].notna() & (
                df["fecha_fin"] < df["fecha_inicio"]
            )
            if inv.any():
                _registrar_metrica(
                    resumen.fechas_rechazadas_por_columna, "fecha_fin", int(inv.sum())
                )
                eliminadas = df.loc[inv].copy()
                eliminadas["_motivo_descarte"] = "promocion_fecha_fin_anterior_a_inicio"
                lista_desc.append(eliminadas)
                resumen.filas_descartadas += int(inv.sum())
                df = df.loc[~inv].copy()

        # Descartar filas con fechas obligatorias invalidas/ausentes tras la validacion
        obligatorias_fecha = [
            c
            for c, _ in cols_fecha_info
            if c in definicion.columnas_no_nulas and c in df.columns
        ]
        if obligatorias_fecha:
            mask_invalida = df[obligatorias_fecha].isna().any(axis=1)
            if mask_invalida.any():
                eliminadas = df.loc[mask_invalida].copy()
                eliminadas["_motivo_descarte"] = f"fecha_obligatoria_invalida_{nombre}"
                lista_desc.append(eliminadas)
                resumen.filas_descartadas += int(mask_invalida.sum())
                df = df.loc[~mask_invalida].copy()

        trabajo[nombre] = df.reset_index(drop=True)
        if lista_desc:
            descartados_totales[nombre] = pd.concat(lista_desc, ignore_index=True)

    return trabajo, resumenes, descartados_totales
