"""Paquete reutilizable de limpieza y calidad de datos para la base de farmacia."""

from limpieza_datos.atipicos import ResumenAtipicosTabla, detectar_y_tratar_atipicos
from limpieza_datos.cargadores import (
    ConfiguracionPostgresql,
    abrir_conexion_postgresql_solo_lectura,
    cargar_desde_csv,
    cargar_desde_postgresql,
    cargar_desde_postgresql_env,
    cargar_desde_sql_copy,
    copiar_tablas,
    exportar_a_csv,
)
from limpieza_datos.configuracion import ConfiguracionLimpieza
from limpieza_datos.duplicados import ResumenDuplicadosTabla, eliminar_duplicados_tablas
from limpieza_datos.esquema import (
    DEFINICION_TABLAS,
    ORDEN_TOPOLOGICO_TABLAS,
    TABLAS_ANALITICAS,
    DefinicionTabla,
    LlaveForanea,
)
from limpieza_datos.fechas import (
    ResumenFechasTabla,
    estandarizar_fechas_tablas,
    parsear_valor_fecha,
)
from limpieza_datos.integridad import (
    ResumenIntegridadTabla,
    aplicar_integridad_referencial,
    verificar_integridad_referencial,
)
from limpieza_datos.normalizacion import (
    ResumenNormalizacionTabla,
    clave_canonica_laboratorio,
    clave_canonica_presentacion,
    clave_canonica_texto,
    normalizar_nombres_tablas,
)
from limpieza_datos.nulos import ResumenNulosTabla, tratar_nulos_tablas
from limpieza_datos.pipeline import LimpiadorFarmacia, ResultadoLimpieza, limpiar_datos
from limpieza_datos.reporte import ReporteCalidad, ReporteTabla

__all__ = [
    "ConfiguracionLimpieza",
    "ConfiguracionPostgresql",
    "DEFINICION_TABLAS",
    "DefinicionTabla",
    "LimpiadorFarmacia",
    "LlaveForanea",
    "ORDEN_TOPOLOGICO_TABLAS",
    "TABLAS_ANALITICAS",
    "ReporteCalidad",
    "ReporteTabla",
    "ResultadoLimpieza",
    "ResumenAtipicosTabla",
    "ResumenDuplicadosTabla",
    "ResumenFechasTabla",
    "ResumenIntegridadTabla",
    "ResumenNormalizacionTabla",
    "ResumenNulosTabla",
    "abrir_conexion_postgresql_solo_lectura",
    "aplicar_integridad_referencial",
    "cargar_desde_csv",
    "cargar_desde_postgresql",
    "cargar_desde_postgresql_env",
    "cargar_desde_sql_copy",
    "clave_canonica_laboratorio",
    "clave_canonica_presentacion",
    "clave_canonica_texto",
    "copiar_tablas",
    "detectar_y_tratar_atipicos",
    "eliminar_duplicados_tablas",
    "estandarizar_fechas_tablas",
    "exportar_a_csv",
    "limpiar_datos",
    "normalizar_nombres_tablas",
    "parsear_valor_fecha",
    "tratar_nulos_tablas",
    "verificar_integridad_referencial",
]
