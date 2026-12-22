"""Normalizacion de nombres de laboratorios y productos por equivalencias y coincidencia controlada."""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Mapping

import pandas as pd

from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.esquema import DEFINICION_TABLAS

_SUFIJOS_LEGALES = (
    "s a de c v",
    "s a de cv",
    "s r l",
    "s a",
    "sa",
    "ltda",
    "limitada",
    "inc",
    "corp",
    "corporation",
    "llc",
    "gmbh",
    "cia",
    "co",
    "sl",
    "srl",
)
_PREFIJOS_LAB = (
    "laboratorios",
    "laboratorio",
    "labs",
    "lab",
    "farmaceuticas",
    "farmaceutica",
    "farma",
    "pharma",
)
_SUFIJOS_LAB = ("farma", "pharma", "laboratorios", "laboratorio", "labs", "lab")
_PATRON_NO_ALNUM = re.compile(r"[^a-z0-9\s]+")
_PATRON_ESPACIOS = re.compile(r"\s+")
_PATRON_UNIDAD_PEGADA = re.compile(r"(\d)\s*(mg|ml|mcg|g|l|ui)\b", re.IGNORECASE)
_PATRON_MULTIPLICADOR = re.compile(r"\bx\s*(\d+)\b", re.IGNORECASE)


@dataclass(slots=True)
class ResumenNormalizacionTabla:
    """Metricas y mapeo de nombres homologados para una tabla."""

    nombres_homologados: int = 0
    entidades_fusionadas: int = 0
    mapeo_nombres: dict[str, str] = field(default_factory=dict)


def limpiar_espacios_unicode(texto: Any) -> Any:
    """Normaliza Unicode NFC y colapsa espacios repetidos conservando nulos."""
    if texto is None or pd.isna(texto):
        return None
    limpio = unicodedata.normalize("NFC", str(texto))
    return _PATRON_ESPACIOS.sub(" ", limpio).strip()


def clave_canonica_texto(texto: str) -> str:
    """Construye una clave comparable sin acentos, mayusculas ni puntuacion."""
    descompuesto = unicodedata.normalize("NFKD", texto)
    sin_acentos = "".join(c for c in descompuesto if not unicodedata.combining(c))
    sin_punt = _PATRON_NO_ALNUM.sub(" ", sin_acentos.lower())
    return _PATRON_ESPACIOS.sub(" ", sin_punt).strip()


def clave_canonica_laboratorio(nombre: str) -> str:
    """Reduce un nombre de laboratorio a su nucleo comparable removiendo sufijos legales."""
    clave = clave_canonica_texto(nombre)
    if not clave:
        return ""

    cambio = True
    while cambio:
        cambio = False
        for sufijo in _SUFIJOS_LEGALES:
            if clave.endswith(f" {sufijo}"):
                candidato = clave[: -(len(sufijo) + 1)].strip()
                if candidato:
                    clave = candidato
                    cambio = True
                    break

    for prefijo in _PREFIJOS_LAB:
        for patron in (f"{prefijo} de ", f"{prefijo} "):
            if clave.startswith(patron):
                candidato = clave[len(patron) :].strip()
                if len(candidato) >= 4:
                    clave = candidato
                    break

    for sufijo in _SUFIJOS_LAB:
        if clave.endswith(f" {sufijo}"):
            candidato = clave[: -(len(sufijo) + 1)].strip()
            if len(candidato) >= 4:
                clave = candidato
                break

    return clave


def clave_canonica_presentacion(presentacion: str) -> str:
    """Normaliza abreviaturas y espacios de presentaciones farmaceuticas para comparacion."""
    clave = clave_canonica_texto(presentacion)
    if not clave:
        return ""
    clave = _PATRON_UNIDAD_PEGADA.sub(r"\1 \2", clave)
    clave = _PATRON_MULTIPLICADOR.sub(r"x \1", clave)
    reemplazos = {
        "tabs": "tabletas",
        "tab": "tabletas",
        "caps": "capsulas",
        "cap": "capsulas",
        "fco": "frasco",
        "amp": "ampolla",
        "sob": "sobres",
    }
    tokens = [reemplazos.get(tok, tok) for tok in clave.split()]
    return " ".join(tokens)


def _tokens_calificadores(clave: str) -> tuple[str, ...]:
    """Extrae tokens cortos o con digitos (p. ej. 'a', 'c', 'b12', '500') que diferencian variantes."""
    return tuple(
        tok for tok in clave.split() if len(tok) <= 2 or any(ch.isdigit() for ch in tok)
    )


def _principios_compatibles(pa_a: str, pa_b: str) -> bool:
    if not pa_a or not pa_b or pa_a == "no aplica" or pa_b == "no aplica":
        return True
    if pa_a == pa_b:
        return True
    if _tokens_calificadores(pa_a) != _tokens_calificadores(pa_b):
        return False
    return _similitud(pa_a, pa_b) >= 0.85


def _similitud(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _tiene_sufijo_legal(nombre: str) -> bool:
    clave = clave_canonica_texto(nombre)
    return any(clave.endswith(f" {s}") for s in _SUFIJOS_LEGALES)


def _puntaje_nombre_canonico(
    nombre: str,
    frecuencia: int,
    es_laboratorio: bool,
) -> tuple[int, int, int, int, int]:
    """Asigna prioridad para elegir la mejor forma de visualizacion en un grupo."""
    sin_sufijo_legal = 0 if (es_laboratorio and _tiene_sufijo_legal(nombre)) else 1
    tiene_acentos = 1 if any(ord(c) > 127 for c in nombre) else 0
    es_mixto = 1 if (not nombre.isupper() and not nombre.islower()) else 0
    return (sin_sufijo_legal, frecuencia, es_mixto, tiene_acentos, -len(nombre))


def _construir_mapa_equivalencias(equivalencias: Mapping[str, str], es_laboratorio: bool) -> dict[str, str]:
    mapa: dict[str, str] = {}
    for variante, canonico in equivalencias.items():
        canon_limpio = limpiar_espacios_unicode(canonico)
        if not canon_limpio:
            continue
        k_texto = clave_canonica_texto(variante)
        if k_texto:
            mapa[k_texto] = canon_limpio
        if es_laboratorio:
            k_lab = clave_canonica_laboratorio(variante)
            if k_lab:
                mapa[k_lab] = canon_limpio
    return mapa


def _remapar_foraneas_tabla(
    tablas: dict[str, pd.DataFrame],
    tabla_padre: str,
    mapeo_ids: Mapping[int, int],
) -> None:
    if not mapeo_ids:
        return
    for nombre_tabla, df in tablas.items():
        definicion = DEFINICION_TABLAS.get(nombre_tabla)
        if definicion is None or df.empty:
            continue
        for fk in definicion.llaves_foraneas:
            if fk.tabla_padre != tabla_padre or fk.columna not in df.columns:
                continue
            df[fk.columna] = df[fk.columna].map(
                lambda v, m=mapeo_ids: m.get(int(v), v) if not pd.isna(v) else v
            )
            if pd.api.types.is_numeric_dtype(df[fk.columna]):
                numerica = pd.to_numeric(df[fk.columna], errors="coerce")
                if (numerica.isna() | (numerica % 1 == 0)).all():
                    df[fk.columna] = numerica.astype("Int64")


def _normalizar_laboratorios(
    tablas: dict[str, pd.DataFrame],
    cfg: ConfiguracionLimpieza,
) -> tuple[ResumenNormalizacionTabla, dict[int, int]]:
    resumen = ResumenNormalizacionTabla()
    if "laboratorio" not in tablas or tablas["laboratorio"].empty:
        return resumen, {}

    df = tablas["laboratorio"].copy()
    if not {"laboratorio_id", "nombre"}.issubset(df.columns):
        return resumen, {}

    frec_referencias: dict[int, int] = {}
    for ref_tabla in ("producto", "abastecimiento"):
        if ref_tabla in tablas and "laboratorio_id" in tablas[ref_tabla].columns:
            conteos = tablas[ref_tabla]["laboratorio_id"].dropna().value_counts()
            for lid, cnt in conteos.items():
                frec_referencias[int(lid)] = frec_referencias.get(int(lid), 0) + int(cnt)

    mapa_equiv = _construir_mapa_equivalencias(cfg.equivalencias_laboratorios, es_laboratorio=True)

    df["_id_num"] = pd.to_numeric(df["laboratorio_id"], errors="coerce")
    df = df.sort_values(by=["_id_num"], kind="mergesort", na_position="last").reset_index(drop=True)

    # Agrupar primero por clave canonica / equivalencia explicita y luego por similitud controlada
    grupos: list[dict[str, Any]] = []
    indice_por_clave: dict[str, int] = {}

    for idx, fila in df.iterrows():
        nombre_orig = str(fila["nombre"])
        nombre_limpio = limpiar_espacios_unicode(nombre_orig) or nombre_orig
        clave_txt = clave_canonica_texto(nombre_limpio)
        clave_lab = clave_canonica_laboratorio(nombre_limpio)
        canon_equiv = mapa_equiv.get(clave_txt) or mapa_equiv.get(clave_lab)
        clave_busqueda = clave_canonica_laboratorio(canon_equiv) if canon_equiv else clave_lab

        grupo_idx = indice_por_clave.get(clave_busqueda)
        if grupo_idx is None and len(clave_busqueda) >= 4:
            mejor_sim = 0.0
            mejor_idx = None
            for g_i, grupo in enumerate(grupos):
                g_clave = grupo["clave"]
                if len(g_clave) < 4:
                    continue
                sim = _similitud(clave_busqueda, g_clave)
                if sim >= cfg.umbral_similitud_laboratorio and sim > mejor_sim:
                    mejor_sim = sim
                    mejor_idx = g_i
            grupo_idx = mejor_idx

        if grupo_idx is None:
            grupo_idx = len(grupos)
            grupos.append(
                {
                    "clave": clave_busqueda,
                    "canon_equiv": canon_equiv,
                    "indices": [],
                }
            )
            indice_por_clave[clave_busqueda] = grupo_idx
        elif canon_equiv and not grupos[grupo_idx]["canon_equiv"]:
            grupos[grupo_idx]["canon_equiv"] = canon_equiv

        grupos[grupo_idx]["indices"].append(idx)

    mapeo_ids: dict[int, int] = {}
    indices_conservar: list[int] = []

    for grupo in grupos:
        idxs: list[int] = grupo["indices"]
        sub = df.loc[idxs]
        canon_equiv = grupo["canon_equiv"]

        if canon_equiv:
            nombre_canonico = canon_equiv
        elif len(idxs) == 1:
            nombre_canonico = limpiar_espacios_unicode(sub.iloc[0]["nombre"])
        else:
            mejor_nombre = ""
            mejor_puntaje: tuple[int, int, int, int, int] | None = None
            for _, fila in sub.iterrows():
                n_limpio = limpiar_espacios_unicode(fila["nombre"])
                lid = int(fila["_id_num"]) if not pd.isna(fila["_id_num"]) else 0
                frec = frec_referencias.get(lid, 0)
                puntaje = _puntaje_nombre_canonico(n_limpio, frec, es_laboratorio=True)
                if mejor_puntaje is None or puntaje > mejor_puntaje:
                    mejor_puntaje = puntaje
                    mejor_nombre = n_limpio
            nombre_canonico = mejor_nombre

        idx_canon = idxs[0]
        id_canon = int(df.at[idx_canon, "_id_num"]) if not pd.isna(df.at[idx_canon, "_id_num"]) else None
        indices_conservar.append(idx_canon)

        for i in idxs:
            orig = str(df.at[i, "nombre"])
            if orig != nombre_canonico:
                resumen.nombres_homologados += 1
                resumen.mapeo_nombres[orig] = nombre_canonico
            if i != idx_canon and id_canon is not None and not pd.isna(df.at[i, "_id_num"]):
                id_dup = int(df.at[i, "_id_num"])
                if id_dup != id_canon:
                    mapeo_ids[id_dup] = id_canon
                    resumen.entidades_fusionadas += 1

        df.at[idx_canon, "nombre"] = nombre_canonico

    df_final = df.loc[indices_conservar].drop(columns=["_id_num"]).reset_index(drop=True)
    tablas["laboratorio"] = df_final
    if mapeo_ids:
        _remapar_foraneas_tabla(tablas, "laboratorio", mapeo_ids)
    return resumen, mapeo_ids


def _normalizar_productos(
    tablas: dict[str, pd.DataFrame],
    cfg: ConfiguracionLimpieza,
) -> tuple[ResumenNormalizacionTabla, dict[int, int]]:
    resumen = ResumenNormalizacionTabla()
    if "producto" not in tablas or tablas["producto"].empty:
        return resumen, {}

    df = tablas["producto"].copy()
    if not {"producto_id", "nombre"}.issubset(df.columns):
        return resumen, {}

    # Limpieza de espacios en atributos descriptivos de producto sin mutar valores ya limpios
    for col_txt in ("principio_activo", "presentacion", "categoria"):
        if col_txt in df.columns:
            df[col_txt] = df[col_txt].map(limpiar_espacios_unicode)

    frec_referencias: dict[int, int] = {}
    for ref_tabla in ("detalle_venta", "inventario", "abastecimiento"):
        if ref_tabla in tablas and "producto_id" in tablas[ref_tabla].columns:
            conteos = tablas[ref_tabla]["producto_id"].dropna().value_counts()
            for pid, cnt in conteos.items():
                frec_referencias[int(pid)] = frec_referencias.get(int(pid), 0) + int(cnt)

    mapa_equiv = _construir_mapa_equivalencias(cfg.equivalencias_productos, es_laboratorio=False)

    df["_id_num"] = pd.to_numeric(df["producto_id"], errors="coerce")
    df = df.sort_values(by=["_id_num"], kind="mergesort", na_position="last").reset_index(drop=True)

    tiene_pres = "presentacion" in df.columns
    tiene_lab = "laboratorio_id" in df.columns
    tiene_pa = "principio_activo" in df.columns

    grupos: list[dict[str, Any]] = []
    indice_por_clave: dict[tuple[str, str], int] = {}

    for idx, fila in df.iterrows():
        nombre_orig = str(fila["nombre"])
        nombre_limpio = limpiar_espacios_unicode(nombre_orig) or nombre_orig
        clave_nom = clave_canonica_texto(nombre_limpio)
        canon_equiv = mapa_equiv.get(clave_nom)
        clave_nom_busq = clave_canonica_texto(canon_equiv) if canon_equiv else clave_nom
        clave_pres = (
            clave_canonica_presentacion(str(fila["presentacion"]))
            if tiene_pres and not pd.isna(fila["presentacion"])
            else ""
        )
        clave_pa = (
            clave_canonica_texto(str(fila["principio_activo"]))
            if tiene_pa and not pd.isna(fila["principio_activo"])
            else ""
        )
        lab_id = (
            int(fila["laboratorio_id"])
            if tiene_lab and not pd.isna(fila["laboratorio_id"])
            else None
        )
        calificadores = _tokens_calificadores(clave_nom_busq)

        clave_compuesta = (clave_nom_busq, clave_pres)
        grupo_idx = indice_por_clave.get(clave_compuesta)

        if grupo_idx is None and len(clave_nom_busq) >= 4:
            mejor_sim = 0.0
            mejor_idx = None
            for g_i, grupo in enumerate(grupos):
                if grupo["clave_pres"] != clave_pres:
                    continue
                if tiene_lab and grupo["lab_id"] != lab_id:
                    continue
                if grupo["calificadores"] != calificadores:
                    continue
                if not _principios_compatibles(grupo["clave_pa"], clave_pa):
                    continue
                if len(grupo["clave_nom"]) < 4:
                    continue
                sim = _similitud(clave_nom_busq, grupo["clave_nom"])
                if sim >= cfg.umbral_similitud_producto and sim > mejor_sim:
                    mejor_sim = sim
                    mejor_idx = g_i
            grupo_idx = mejor_idx

        if grupo_idx is None:
            grupo_idx = len(grupos)
            grupos.append(
                {
                    "clave_nom": clave_nom_busq,
                    "clave_pres": clave_pres,
                    "clave_pa": clave_pa,
                    "calificadores": calificadores,
                    "lab_id": lab_id,
                    "canon_equiv": canon_equiv,
                    "indices": [],
                }
            )
            indice_por_clave[clave_compuesta] = grupo_idx
        elif canon_equiv and not grupos[grupo_idx]["canon_equiv"]:
            grupos[grupo_idx]["canon_equiv"] = canon_equiv

        grupos[grupo_idx]["indices"].append(idx)

    mapeo_ids: dict[int, int] = {}
    indices_conservar: list[int] = []

    for grupo in grupos:
        idxs: list[int] = grupo["indices"]
        sub = df.loc[idxs]
        canon_equiv = grupo["canon_equiv"]

        if canon_equiv:
            nombre_canonico = canon_equiv
        elif len(idxs) == 1:
            nombre_canonico = limpiar_espacios_unicode(sub.iloc[0]["nombre"])
        else:
            mejor_nombre = ""
            mejor_puntaje: tuple[int, int, int, int, int] | None = None
            for _, fila in sub.iterrows():
                n_limpio = limpiar_espacios_unicode(fila["nombre"])
                pid = int(fila["_id_num"]) if not pd.isna(fila["_id_num"]) else 0
                frec = frec_referencias.get(pid, 0)
                puntaje = _puntaje_nombre_canonico(n_limpio, frec, es_laboratorio=False)
                if mejor_puntaje is None or puntaje > mejor_puntaje:
                    mejor_puntaje = puntaje
                    mejor_nombre = n_limpio
            nombre_canonico = mejor_nombre

        idx_canon = idxs[0]
        id_canon = int(df.at[idx_canon, "_id_num"]) if not pd.isna(df.at[idx_canon, "_id_num"]) else None
        indices_conservar.append(idx_canon)

        for i in idxs:
            orig = str(df.at[i, "nombre"])
            if orig != nombre_canonico:
                resumen.nombres_homologados += 1
                resumen.mapeo_nombres[orig] = nombre_canonico
            if i != idx_canon and id_canon is not None and not pd.isna(df.at[i, "_id_num"]):
                id_dup = int(df.at[i, "_id_num"])
                if id_dup != id_canon:
                    mapeo_ids[id_dup] = id_canon
                    resumen.entidades_fusionadas += 1

        df.at[idx_canon, "nombre"] = nombre_canonico

    df_final = df.loc[indices_conservar].drop(columns=["_id_num"]).reset_index(drop=True)
    tablas["producto"] = df_final
    if mapeo_ids:
        _remapar_foraneas_tabla(tablas, "producto", mapeo_ids)
    return resumen, mapeo_ids


def normalizar_nombres_tablas(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> tuple[
    dict[str, pd.DataFrame],
    dict[str, ResumenNormalizacionTabla],
    dict[str, dict[int, int]],
]:
    """Normaliza nombres de laboratorios y productos y limpia texto en catalogos relacionados."""
    cfg = configuracion or ConfiguracionLimpieza()
    trabajo = copiar_tablas(tablas)
    resumenes: dict[str, ResumenNormalizacionTabla] = {
        nombre: ResumenNormalizacionTabla() for nombre in trabajo
    }
    mapeos: dict[str, dict[int, int]] = {}

    res_lab, map_lab = _normalizar_laboratorios(trabajo, cfg)
    if "laboratorio" in trabajo:
        resumenes["laboratorio"] = res_lab
    if map_lab:
        mapeos["laboratorio"] = map_lab

    res_prod, map_prod = _normalizar_productos(trabajo, cfg)
    if "producto" in trabajo:
        resumenes["producto"] = res_prod
    if map_prod:
        mapeos["producto"] = map_prod

    # Limpieza basica de espacios en textos de catalogos auxiliares (sin alterar hash_contrasena)
    columnas_texto_aux: dict[str, tuple[str, ...]] = {
        "sucursal": ("nombre", "region"),
        "cliente": ("nombre", "municipio"),
        "reporte_epidemiologico": ("region",),
        "enfermedad": ("nombre", "sintomas"),
        "promocion": ("nombre", "categoria"),
        "evento_sucursal": ("descripcion",),
    }
    for nombre_tabla, cols in columnas_texto_aux.items():
        if nombre_tabla not in trabajo or trabajo[nombre_tabla].empty:
            continue
        df = trabajo[nombre_tabla]
        for col in cols:
            if col in df.columns:
                df[col] = df[col].map(limpiar_espacios_unicode)

    return trabajo, resumenes, mapeos
