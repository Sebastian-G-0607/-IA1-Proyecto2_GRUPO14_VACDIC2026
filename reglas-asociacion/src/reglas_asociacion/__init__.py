"""Módulo 12: Minería de reglas de asociación y recomendación de productos."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from reglas_asociacion.canastas import ResultadoCanastas, construir_canastas, resumir_comparacion_niveles
from reglas_asociacion.datos import (
    cargar_tablas_csv,
    cargar_tablas_postgres,
    cargar_tablas_sql_copy,
    construir_catalogo_vivo,
    filtrar_hasta_fecha_corte,
    normalizar_tablas,
)
from reglas_asociacion.evaluacion import evaluar_temporal
from reglas_asociacion.exportador import (
    exportar_artefactos_atomico,
    generar_reporte_html,
    validar_contrato_artefactos,
)
from reglas_asociacion.mineria import ResultadoMineria, minar_reglas
from reglas_asociacion.negocio import (
    ADVERTENCIA_COMERCIAL_CLIENTE,
    analizar_asociacion_no_evidente,
    generar_propuestas_comerciales,
    recomendar_productos,
    resumir_filtros_negocio,
)

if TYPE_CHECKING:
    from reglas_asociacion.cli import ejecutar_pipeline_reglas


def __getattr__(name: str) -> Any:
    if name == "ejecutar_pipeline_reglas":
        from reglas_asociacion.cli import ejecutar_pipeline_reglas as fn

        return fn
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ADVERTENCIA_COMERCIAL_CLIENTE",
    "ResultadoCanastas",
    "ResultadoMineria",
    "analizar_asociacion_no_evidente",
    "cargar_tablas_csv",
    "cargar_tablas_postgres",
    "cargar_tablas_sql_copy",
    "construir_canastas",
    "construir_catalogo_vivo",
    "ejecutar_pipeline_reglas",
    "evaluar_temporal",
    "exportar_artefactos_atomico",
    "filtrar_hasta_fecha_corte",
    "generar_propuestas_comerciales",
    "generar_reporte_html",
    "minar_reglas",
    "normalizar_tablas",
    "recomendar_productos",
    "resumir_comparacion_niveles",
    "resumir_filtros_negocio",
    "validar_contrato_artefactos",
]
