"""Motor de inferencia clínica en SWI-Prolog vía janus-swi."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any
import unicodedata


def _bootstrap_swipl_env() -> None:
    """Detecta SWI-Prolog en PATH para que janus_swi funcione en Windows y Linux."""
    swipl_bin = shutil.which("swipl")
    if swipl_bin:
        resolved = Path(swipl_bin).resolve()
        swipl_dir = resolved.parent
        for candidate in resolved.parents[:4]:
            if (candidate / "boot.prc").exists():
                os.environ.setdefault("SWI_HOME_DIR", str(candidate))
                break
        if os.name == "nt" and hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(swipl_dir))


_bootstrap_swipl_env()
import janus_swi as janus  # noqa: E402


def strip_accents(text: str) -> str:
    """Elimina tildes y diacríticos manteniendo caracteres ASCII base."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def to_prolog_atom(text: str) -> str:
    """Convierte texto libre a un átomo snake_case sin acentos."""
    clean = strip_accents(text).lower().strip()
    clean = re.sub(r"[^a-z0-9]+", "_", clean)
    return clean.strip("_")


def normalize_symptom(text: str) -> str:
    """Normaliza un síntoma preservando patrones críticos de signos de alarma."""
    clean = strip_accents(text).lower().strip()
    if "fiebre" in clean and (
        "> 39" in clean
        or ">39" in clean
        or "mayor a 39" in clean
        or "mayor de 39" in clean
        or "mas de 3 dias" in clean
        or "mas de tres dias" in clean
        or "persistente" in clean
    ):
        return "fiebre_mayor_39_mas_3_dias"
    if "dificultad" in clean and "respir" in clean:
        return "dificultad_para_respirar"
    if "dolor" in clean and "pecho" in clean:
        return "dolor_en_el_pecho"
    if "dolor" in clean and "cuerpo" in clean:
        return "dolor_de_cuerpo"
    if "dolor" in clean and "cabeza" in clean:
        return "dolor_de_cabeza"
    if "dolor" in clean and "garganta" in clean:
        return "dolor_de_garganta_intenso"
    if "dolor" in clean and "abdominal" in clean and ("intenso" in clean or "fuerte" in clean or "agudo" in clean):
        return "dolor_abdominal_intenso"
    return to_prolog_atom(text)


def normalize_allergy(text: str) -> str:
    """Normaliza una alergia removiendo frases introductorias comunes."""
    clean = strip_accents(text).lower().strip()
    clean = re.sub(r"^(?:alergia|alergico|alergica|intolerancia)\s+(?:a|al|a la|a los|a las)\s+", "", clean)
    return to_prolog_atom(clean)


def normalize_med_or_diag(text: str) -> str:
    """Normaliza nombres de medicamentos, principios activos o diagnósticos."""
    return to_prolog_atom(text)


class PrologEngine:
    """Wrapper thread-safe sobre janus_swi para la base de conocimiento de Medicina."""

    def __init__(self, main_pl_path: Path) -> None:
        self._main_pl_path = Path(main_pl_path).resolve()
        if not self._main_pl_path.exists():
            raise FileNotFoundError(f"No se encontró el archivo Prolog principal: {self._main_pl_path}")
        self._lock = threading.RLock()
        with self._lock:
            janus.consult(self._main_pl_path.as_posix())

    def _query_once(self, query: str, inputs: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._lock:
            result = janus.query_once(query, inputs or {})
        if not result or not result.get("truth", False):
            raise RuntimeError(f"La consulta Prolog no tuvo éxito: {query}")
        return result

    def diagnosticar(
        self,
        sintomas: list[str],
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> dict[str, Any]:
        """Ejecuta el motor diagnóstico en Prolog sin inventario ni LLM."""
        sint_atoms = [s for s in (normalize_symptom(item) for item in sintomas) if s]
        alerg_atoms = [a for a in (normalize_allergy(item) for item in (alergias or [])) if a]
        med_atoms = [m for m in (normalize_med_or_diag(item) for item in (medicamentos_actuales or [])) if m]
        res = self._query_once(
            "py_diagnosticar(Sintomas, Edad, Peso, Embarazo, Alergias, Meds, Out)",
            {
                "Sintomas": sint_atoms,
                "Edad": edad,
                "Peso": peso_kg,
                "Embarazo": bool(embarazo),
                "Alergias": alerg_atoms,
                "Meds": med_atoms,
            },
        )
        return dict(res["Out"])

    def recomendar_medicamento(
        self,
        diagnostico: str,
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
        sintomas: list[str] | None = None,
    ) -> dict[str, Any]:
        """Obtiene medicamentos seguros y descartados en Prolog según perfil clínico."""
        diag_atom = normalize_med_or_diag(diagnostico)
        alerg_atoms = [a for a in (normalize_allergy(item) for item in (alergias or [])) if a]
        med_atoms = [m for m in (normalize_med_or_diag(item) for item in (medicamentos_actuales or [])) if m]
        sint_atoms = [s for s in (normalize_symptom(item) for item in (sintomas or [])) if s]
        res = self._query_once(
            "py_recomendar(Diag, Edad, Peso, Embarazo, Alergias, Meds, Sintomas, Out)",
            {
                "Diag": diag_atom,
                "Edad": edad,
                "Peso": peso_kg,
                "Embarazo": bool(embarazo),
                "Alergias": alerg_atoms,
                "Meds": med_atoms,
                "Sintomas": sint_atoms,
            },
        )
        return dict(res["Out"])

    def verificar_interacciones(self, medicamentos: list[str]) -> dict[str, Any]:
        """Verifica interacciones farmacológicas por pares en Prolog."""
        med_atoms = [m for m in (normalize_med_or_diag(item) for item in medicamentos) if m]
        res = self._query_once(
            "py_verificar_interacciones(Meds, Out)",
            {"Meds": med_atoms},
        )
        return dict(res["Out"])

    def alternativas_seguras(
        self,
        medicamento: str,
        edad: int,
        peso_kg: float,
        embarazo: bool = False,
        alergias: list[str] | None = None,
        medicamentos_actuales: list[str] | None = None,
    ) -> dict[str, Any]:
        """Obtiene alternativas equivalentes y seguras en Prolog para un medicamento."""
        med_atom = normalize_med_or_diag(medicamento)
        alerg_atoms = [a for a in (normalize_allergy(item) for item in (alergias or [])) if a]
        med_atoms = [m for m in (normalize_med_or_diag(item) for item in (medicamentos_actuales or [])) if m]
        res = self._query_once(
            "py_alternativas(Med, Edad, Peso, Embarazo, Alergias, Meds, Out)",
            {
                "Med": med_atom,
                "Edad": edad,
                "Peso": peso_kg,
                "Embarazo": bool(embarazo),
                "Alergias": alerg_atoms,
                "Meds": med_atoms,
            },
        )
        return dict(res["Out"])

    def resolver_medicamento(self, entrada: str) -> dict[str, Any]:
        """Resuelve nombre comercial o principio activo en la base de Prolog."""
        med_atom = normalize_med_or_diag(entrada)
        if not med_atom:
            return {"encontrado": False}
        res = self._query_once("py_resolver_medicamento(Entrada, Out)", {"Entrada": med_atom})
        return dict(res["Out"])

    def listar_enfermedades(self) -> list[dict[str, Any]]:
        """Devuelve todas las enfermedades de la base de conocimiento Prolog."""
        res = self._query_once("py_listar_enfermedades(Out)")
        return list(res["Out"])

    def ficha_medicamento(self, principio_activo: str) -> list[dict[str, Any]]:
        """Devuelve la ficha clínica de uno o todos ('all') los medicamentos."""
        atom = "all" if principio_activo.strip().lower() == "all" else normalize_med_or_diag(principio_activo)
        res = self._query_once("py_ficha_medicamento(PA, Out)", {"PA": atom})
        return list(res["Out"])

    def listar_signos_alarma(self) -> list[dict[str, Any]]:
        """Devuelve los signos de alarma y destino de referencia."""
        res = self._query_once("py_signos_alarma(Out)")
        return list(res["Out"])

    def sync_enfermedad(
        self,
        nombre: str,
        origen: str,
        gravedad: str,
        sintomas: list[str],
    ) -> None:
        """Sincroniza una enfermedad proveniente de la BD hacia hechos dinámicos."""
        enf_id = normalize_med_or_diag(nombre)
        sint_atoms = [s for s in (normalize_symptom(item) for item in sintomas) if s]
        self._query_once(
            "api_sync_enfermedad(EnfId, Nombre, Origen, Gravedad, Sints)",
            {
                "EnfId": enf_id,
                "Nombre": nombre,
                "Origen": normalize_med_or_diag(origen) or "comun",
                "Gravedad": normalize_med_or_diag(gravedad) or "moderada",
                "Sints": sint_atoms,
            },
        )

    def sync_producto(
        self,
        nombre: str,
        principio_activo: str,
        presentacion: str,
        requiere_receta: bool,
        indicaciones: list[str] | None = None,
        dosis_referencia: str = "",
    ) -> None:
        """Sincroniza un producto de la BD hacia hechos dinámicos en Prolog."""
        med_id = normalize_med_or_diag(nombre)
        pa_atom = normalize_med_or_diag(principio_activo) or "no_aplica"
        ind_atoms = [i for i in (normalize_med_or_diag(item) for item in (indicaciones or [])) if i]
        self._query_once(
            "api_sync_producto(MedId, Nombre, PA, Pres, Receta, Inds, Dosis)",
            {
                "MedId": med_id,
                "Nombre": nombre,
                "PA": pa_atom,
                "Pres": presentacion,
                "Receta": bool(requiere_receta),
                "Inds": ind_atoms,
                "Dosis": dosis_referencia,
            },
        )
