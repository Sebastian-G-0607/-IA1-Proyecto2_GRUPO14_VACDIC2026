"""Generacion del reporte comparativo de calidad de datos antes y despues de la limpieza."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Mapping

import pandas as pd

from limpieza_datos.atipicos import ResumenAtipicosTabla
from limpieza_datos.duplicados import ResumenDuplicadosTabla
from limpieza_datos.fechas import ResumenFechasTabla
from limpieza_datos.integridad import ResumenIntegridadTabla
from limpieza_datos.normalizacion import ResumenNormalizacionTabla
from limpieza_datos.nulos import ResumenNulosTabla


@dataclass(slots=True)
class ReporteTabla:
    """Resumen comparativo de limpieza y calidad para una tabla individual."""

    tabla: str
    filas_antes: int
    filas_despues: int
    filas_eliminadas: int
    nulos_detectados: int
    nulos_imputados: int
    nulos_descartados: int
    nulos_restantes: int
    nulos_por_columna_antes: dict[str, int] = field(default_factory=dict)
    nulos_por_columna_despues: dict[str, int] = field(default_factory=dict)
    duplicados_exactos_detectados: int = 0
    duplicados_exactos_eliminados: int = 0
    duplicados_logicos_detectados: int = 0
    duplicados_logicos_eliminados: int = 0
    fechas_corregidas: int = 0
    fechas_rechazadas: int = 0
    atipicos_detectados: int = 0
    atipicos_acotados_o_corregidos: int = 0
    atipicos_eliminados: int = 0
    atipicos_gestionados: int = 0
    reglas_atipicos: list[str] = field(default_factory=list)
    nombres_homologados: int = 0
    entidades_fusionadas: int = 0
    mapeo_nombres: dict[str, str] = field(default_factory=dict)
    integridad_huerfanos_eliminados: int = 0
    integridad_fk_nulificadas: int = 0
    totales_venta_recalculados: int = 0

    @property
    def duplicados_detectados_total(self) -> int:
        return self.duplicados_exactos_detectados + self.duplicados_logicos_detectados

    @property
    def duplicados_eliminados_total(self) -> int:
        return self.duplicados_exactos_eliminados + self.duplicados_logicos_eliminados


@dataclass(slots=True)
class ReporteCalidad:
    """Reporte comparativo global y por tabla generado automaticamente al limpiar datos."""

    por_tabla: dict[str, ReporteTabla] = field(default_factory=dict)

    @property
    def resumen_global(self) -> dict[str, int]:
        tablas = self.por_tabla.values()
        return {
            "tablas_procesadas": len(self.por_tabla),
            "filas_antes": sum(t.filas_antes for t in tablas),
            "filas_despues": sum(t.filas_despues for t in tablas),
            "filas_eliminadas": sum(t.filas_eliminadas for t in tablas),
            "nulos_detectados": sum(t.nulos_detectados for t in tablas),
            "nulos_imputados": sum(t.nulos_imputados for t in tablas),
            "nulos_descartados": sum(t.nulos_descartados for t in tablas),
            "nulos_restantes": sum(t.nulos_restantes for t in tablas),
            "duplicados_exactos_detectados": sum(t.duplicados_exactos_detectados for t in tablas),
            "duplicados_exactos_eliminados": sum(t.duplicados_exactos_eliminados for t in tablas),
            "duplicados_logicos_detectados": sum(t.duplicados_logicos_detectados for t in tablas),
            "duplicados_logicos_eliminados": sum(t.duplicados_logicos_eliminados for t in tablas),
            "duplicados_detectados_total": sum(t.duplicados_detectados_total for t in tablas),
            "duplicados_eliminados_total": sum(t.duplicados_eliminados_total for t in tablas),
            "fechas_corregidas": sum(t.fechas_corregidas for t in tablas),
            "fechas_rechazadas": sum(t.fechas_rechazadas for t in tablas),
            "atipicos_detectados": sum(t.atipicos_detectados for t in tablas),
            "atipicos_gestionados": sum(t.atipicos_gestionados for t in tablas),
            "nombres_homologados": sum(t.nombres_homologados for t in tablas),
            "entidades_fusionadas": sum(t.entidades_fusionadas for t in tablas),
            "integridad_huerfanos_eliminados": sum(
                t.integridad_huerfanos_eliminados for t in tablas
            ),
            "integridad_fk_nulificadas": sum(t.integridad_fk_nulificadas for t in tablas),
            "totales_venta_recalculados": sum(t.totales_venta_recalculados for t in tablas),
        }

    def a_diccionario(self) -> dict[str, Any]:
        tablas_dict: dict[str, Any] = {}
        for nombre, rep in self.por_tabla.items():
            datos = asdict(rep)
            datos["duplicados_detectados_total"] = rep.duplicados_detectados_total
            datos["duplicados_eliminados_total"] = rep.duplicados_eliminados_total
            tablas_dict[nombre] = datos
        return {
            "resumen_global": self.resumen_global,
            "por_tabla": tablas_dict,
        }

    def a_json(self, indent: int = 2) -> str:
        return json.dumps(self.a_diccionario(), ensure_ascii=False, indent=indent)

    def guardar_json(self, ruta_destino: str | Path) -> Path:
        destino = Path(ruta_destino)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(self.a_json(), encoding="utf-8")
        return destino

    def a_dataframe(self) -> pd.DataFrame:
        filas = []
        for rep in self.por_tabla.values():
            filas.append(
                {
                    "tabla": rep.tabla,
                    "filas_antes": rep.filas_antes,
                    "filas_despues": rep.filas_despues,
                    "filas_eliminadas": rep.filas_eliminadas,
                    "nulos_detectados": rep.nulos_detectados,
                    "nulos_imputados": rep.nulos_imputados,
                    "nulos_descartados": rep.nulos_descartados,
                    "nulos_restantes": rep.nulos_restantes,
                    "duplicados_exactos_detectados": rep.duplicados_exactos_detectados,
                    "duplicados_exactos_eliminados": rep.duplicados_exactos_eliminados,
                    "duplicados_logicos_detectados": rep.duplicados_logicos_detectados,
                    "duplicados_logicos_eliminados": rep.duplicados_logicos_eliminados,
                    "fechas_corregidas": rep.fechas_corregidas,
                    "fechas_rechazadas": rep.fechas_rechazadas,
                    "atipicos_detectados": rep.atipicos_detectados,
                    "atipicos_gestionados": rep.atipicos_gestionados,
                    "nombres_homologados": rep.nombres_homologados,
                    "integridad_huerfanos_eliminados": rep.integridad_huerfanos_eliminados,
                    "totales_venta_recalculados": rep.totales_venta_recalculados,
                }
            )
        return pd.DataFrame(filas)


def construir_reporte_calidad(
    filas_antes: Mapping[str, int],
    tablas_finales: Mapping[str, pd.DataFrame],
    resumen_nulos: Mapping[str, ResumenNulosTabla],
    resumen_duplicados: Mapping[str, ResumenDuplicadosTabla],
    resumen_fechas: Mapping[str, ResumenFechasTabla],
    resumen_atipicos: Mapping[str, ResumenAtipicosTabla],
    resumen_normalizacion: Mapping[str, ResumenNormalizacionTabla],
    resumen_integridad: Mapping[str, ResumenIntegridadTabla],
) -> ReporteCalidad:
    """Ensambla el reporte comparativo combinando todas las etapas de limpieza."""
    por_tabla: dict[str, ReporteTabla] = {}

    for nombre, df_final in tablas_finales.items():
        n_antes = int(filas_antes.get(nombre, 0))
        n_despues = int(len(df_final))

        rn = resumen_nulos.get(nombre, ResumenNulosTabla())
        rd = resumen_duplicados.get(nombre, ResumenDuplicadosTabla())
        rf = resumen_fechas.get(nombre, ResumenFechasTabla())
        ra = resumen_atipicos.get(nombre, ResumenAtipicosTabla())
        rnorm = resumen_normalizacion.get(nombre, ResumenNormalizacionTabla())
        ri = resumen_integridad.get(nombre, ResumenIntegridadTabla())

        nulos_col_despues = {
            col: int(df_final[col].isna().sum())
            for col in df_final.columns
            if df_final[col].isna().any()
        }

        por_tabla[nombre] = ReporteTabla(
            tabla=nombre,
            filas_antes=n_antes,
            filas_despues=n_despues,
            filas_eliminadas=max(0, n_antes - n_despues),
            nulos_detectados=rn.nulos_detectados_total,
            nulos_imputados=rn.nulos_imputados_total,
            nulos_descartados=rn.filas_descartadas,
            nulos_restantes=sum(nulos_col_despues.values()),
            nulos_por_columna_antes=dict(rn.nulos_detectados_por_columna),
            nulos_por_columna_despues=nulos_col_despues,
            duplicados_exactos_detectados=rd.duplicados_exactos_detectados,
            duplicados_exactos_eliminados=rd.duplicados_exactos_eliminados,
            duplicados_logicos_detectados=rd.duplicados_logicos_detectados,
            duplicados_logicos_eliminados=rd.duplicados_logicos_eliminados,
            fechas_corregidas=rf.fechas_corregidas_total,
            fechas_rechazadas=rf.fechas_rechazadas_total,
            atipicos_detectados=ra.atipicos_detectados_total,
            atipicos_acotados_o_corregidos=ra.atipicos_acotados_o_corregidos,
            atipicos_eliminados=ra.filas_eliminadas,
            atipicos_gestionados=ra.atipicos_gestionados_total,
            reglas_atipicos=list(ra.reglas_aplicadas),
            nombres_homologados=rnorm.nombres_homologados,
            entidades_fusionadas=rnorm.entidades_fusionadas,
            mapeo_nombres=dict(rnorm.mapeo_nombres),
            integridad_huerfanos_eliminados=ri.huerfanos_eliminados,
            integridad_fk_nulificadas=ri.fk_nulificadas,
            totales_venta_recalculados=ri.totales_recalculados,
        )

    return ReporteCalidad(por_tabla=por_tabla)
