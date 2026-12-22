"""Orquestador reutilizable del flujo completo de limpieza y calidad de datos."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

import pandas as pd

from limpieza_datos.atipicos import detectar_y_tratar_atipicos
from limpieza_datos.cargadores import copiar_tablas
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.duplicados import eliminar_duplicados_tablas
from limpieza_datos.fechas import estandarizar_fechas_tablas
from limpieza_datos.integridad import (
    aplicar_integridad_referencial,
    verificar_integridad_referencial,
)
from limpieza_datos.normalizacion import normalizar_nombres_tablas
from limpieza_datos.nulos import tratar_nulos_tablas
from limpieza_datos.reporte import ReporteCalidad, construir_reporte_calidad


@dataclass(slots=True)
class ResultadoLimpieza:
    """Resultado estructurado listo para pronostico, clasificacion y reglas de asociacion."""

    tablas: dict[str, pd.DataFrame]
    reporte: ReporteCalidad
    duplicados_logicos_detectados: dict[str, pd.DataFrame] = field(default_factory=dict)
    registros_descartados: dict[str, pd.DataFrame] = field(default_factory=dict)
    mapeo_ids: dict[str, dict[int, int]] = field(default_factory=dict)
    violaciones_integridad: list[str] = field(default_factory=list)


def _combinar_descartados(
    *colecciones: Mapping[str, pd.DataFrame],
) -> dict[str, pd.DataFrame]:
    acumulado: dict[str, list[pd.DataFrame]] = {}
    for coleccion in colecciones:
        for nombre, df in coleccion.items():
            if not df.empty:
                acumulado.setdefault(nombre, []).append(df)
    return {
        nombre: (
            partes[0].reset_index(drop=True)
            if len(partes) == 1
            else pd.concat([p.astype(object) for p in partes], ignore_index=True)
        )
        for nombre, partes in acumulado.items()
    }


def _combinar_mapeos_ids(
    *colecciones: Mapping[str, Mapping[int, int]],
) -> dict[str, dict[int, int]]:
    combinado: dict[str, dict[int, int]] = {}
    for coleccion in colecciones:
        for tabla, mapa in coleccion.items():
            actual = combinado.setdefault(tabla, {})
            for origen, destino in mapa.items():
                actual[origen] = destino
            # Resolver cadenas transitivas (A -> B y B -> C => A -> C)
            for clave in list(actual.keys()):
                objetivo = actual[clave]
                visitados: set[int] = {clave}
                while objetivo in actual and objetivo not in visitados:
                    visitados.add(objetivo)
                    objetivo = actual[objetivo]
                actual[clave] = objetivo
    return combinado


class LimpiadorFarmacia:
    """Ejecuta de manera ordenada e idempotente todas las etapas de limpieza de datos."""

    def __init__(self, configuracion: ConfiguracionLimpieza | None = None) -> None:
        self.configuracion = configuracion or ConfiguracionLimpieza()

    def ejecutar(self, tablas: Mapping[str, pd.DataFrame]) -> ResultadoLimpieza:
        """Limpia una copia independiente de las tablas y genera el reporte comparativo."""
        entrada = copiar_tablas(tablas)
        filas_antes = {nombre: len(df) for nombre, df in entrada.items()}

        paso_nulos, res_nulos, desc_nulos = tratar_nulos_tablas(entrada, self.configuracion)
        paso_fechas, res_fechas, desc_fechas = estandarizar_fechas_tablas(
            paso_nulos, self.configuracion
        )
        paso_norm, res_norm, map_norm = normalizar_nombres_tablas(
            paso_fechas, self.configuracion
        )
        paso_dup, res_dup, logicos_dup, map_dup = eliminar_duplicados_tablas(
            paso_norm, self.configuracion
        )
        paso_atip, res_atip, desc_atip = detectar_y_tratar_atipicos(
            paso_dup, self.configuracion
        )

        mapeo_total = _combinar_mapeos_ids(map_norm, map_dup)
        tablas_limpias, res_int, desc_int = aplicar_integridad_referencial(
            paso_atip, self.configuracion, mapeos_ids=mapeo_total
        )

        reporte = construir_reporte_calidad(
            filas_antes=filas_antes,
            tablas_finales=tablas_limpias,
            resumen_nulos=res_nulos,
            resumen_duplicados=res_dup,
            resumen_fechas=res_fechas,
            resumen_atipicos=res_atip,
            resumen_normalizacion=res_norm,
            resumen_integridad=res_int,
        )

        violaciones = verificar_integridad_referencial(tablas_limpias)
        descartados = _combinar_descartados(desc_nulos, desc_fechas, desc_atip, desc_int)

        return ResultadoLimpieza(
            tablas=tablas_limpias,
            reporte=reporte,
            duplicados_logicos_detectados=logicos_dup,
            registros_descartados=descartados,
            mapeo_ids=mapeo_total,
            violaciones_integridad=violaciones,
        )


def limpiar_datos(
    tablas: Mapping[str, pd.DataFrame],
    configuracion: ConfiguracionLimpieza | None = None,
) -> ResultadoLimpieza:
    """Punto de entrada funcional para reutilizar la limpieza desde otros modulos analiticos."""
    return LimpiadorFarmacia(configuracion=configuracion).ejecutar(tablas)
