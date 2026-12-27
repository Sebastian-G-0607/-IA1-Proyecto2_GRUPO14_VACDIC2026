"""Etapa de carga solo lectura y limpieza reutilizando el modulo limpieza-datos."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

import pandas as pd
from limpieza_datos import (
    TABLAS_ANALITICAS,
    ConfiguracionLimpieza,
    ConfiguracionPostgresql,
    ReporteCalidad,
    ResultadoLimpieza,
    cargar_desde_csv,
    cargar_desde_postgresql_env,
    cargar_desde_sql_copy,
    limpiar_datos,
)

from robotin_pipeline.config import ConfiguracionPipeline

TABLAS_REQUERIDAS: tuple[str, ...] = (
    "sucursal",
    "laboratorio",
    "producto",
    "cliente",
    "venta",
    "detalle_venta",
    "inventario",
    "abastecimiento",
    "promocion",
    "reporte_epidemiologico",
    "evento_sucursal",
)


@dataclass(frozen=True)
class ResultadoEtapaLimpieza:
    """Salida estructurada de la etapa de carga y limpieza de datos."""

    resultado_limpieza: ResultadoLimpieza
    tablas_limpias: dict[str, pd.DataFrame]
    reporte_calidad: ReporteCalidad
    reporte_dict: dict[str, Any]
    origen_descripcion: str
    fecha_min_ventas: date | None
    fecha_max_ventas: date | None


def _cargar_tablas_fuente(config: ConfiguracionPipeline) -> tuple[dict[str, pd.DataFrame], str]:
    if config.database_url is not None:
        cfg_pg = ConfiguracionPostgresql(
            dsn=config.database_url,
            esquema=config.db_schema,
        )
        tablas = cargar_desde_postgresql_env(
            configuracion=cfg_pg,
            tablas=TABLAS_ANALITICAS,
            omitir_sin_permiso=True,
        )
        return tablas, f"postgresql:{config.db_schema}"

    if config.fuente_sql is not None:
        tablas = cargar_desde_sql_copy(
            ruta_sql=config.fuente_sql,
            tablas=TABLAS_ANALITICAS,
            esquema=config.db_schema,
        )
        return tablas, f"sql:{config.fuente_sql.name}"

    if config.fuente_csv_dir is not None:
        tablas = cargar_desde_csv(
            directorio=config.fuente_csv_dir,
            tablas=TABLAS_ANALITICAS,
        )
        return tablas, f"csv:{config.fuente_csv_dir.name}"

    raise ValueError("No se encontro una fuente de datos configurada.")


def ejecutar_etapa_limpieza(
    config: ConfiguracionPipeline,
    configuracion_limpieza: ConfiguracionLimpieza | None = None,
) -> tuple[ResultadoEtapaLimpieza, dict[str, Any]]:
    """Carga las tablas en modo solo lectura y aplica la limpieza reutilizable."""
    tablas_crudas, origen = _cargar_tablas_fuente(config)

    faltantes = [tabla for tabla in TABLAS_REQUERIDAS if tabla not in tablas_crudas]
    if faltantes:
        raise ValueError(
            f"La fuente de datos ({origen}) no contiene las tablas requeridas: {', '.join(faltantes)}."
        )

    res_limpieza = limpiar_datos(
        tablas_crudas,
        configuracion=configuracion_limpieza or ConfiguracionLimpieza(),
    )
    tablas_limpias = res_limpieza.tablas
    reporte = res_limpieza.reporte
    reporte_dict = reporte.a_diccionario()

    fechas_venta = pd.to_datetime(tablas_limpias["venta"]["fecha"], errors="coerce").dropna()
    fecha_min = fechas_venta.min().date() if not fechas_venta.empty else None
    fecha_max = fechas_venta.max().date() if not fechas_venta.empty else None

    salida = ResultadoEtapaLimpieza(
        resultado_limpieza=res_limpieza,
        tablas_limpias=tablas_limpias,
        reporte_calidad=reporte,
        reporte_dict=reporte_dict,
        origen_descripcion=origen,
        fecha_min_ventas=fecha_min,
        fecha_max_ventas=fecha_max,
    )
    resumen = reporte_dict.get("resumen_global", {})
    detalle = {
        "origen": origen,
        "tablas_procesadas": len(tablas_limpias),
        "filas_antes": resumen.get("filas_antes", 0),
        "filas_despues": resumen.get("filas_despues", 0),
        "duplicados_eliminados": (
            resumen.get("duplicados_exactos_eliminados", 0)
            + resumen.get("duplicados_logicos_eliminados", 0)
        ),
        "rango_ventas": {
            "inicio": fecha_min.isoformat() if fecha_min else None,
            "fin": fecha_max.isoformat() if fecha_max else None,
        },
    }
    return salida, detalle
