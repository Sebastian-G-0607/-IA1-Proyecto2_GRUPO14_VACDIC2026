"""Configuracion parametrizable para el modulo de limpieza de datos."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True, slots=True)
class ConfiguracionLimpieza:
    """Parametros de negocio y umbrales estadisticos para controlar la limpieza."""

    # Rango de fechas validas (sin depender de fechas especificas de un conjunto de practica)
    anio_minimo_operativo: int = 1990
    anio_maximo_operativo: int = 2035
    anio_minimo_nacimiento: int = 1900
    fecha_maxima_nacimiento: date | None = None
    edad_maxima_cliente: int = 120

    # Duplicados logicos en ventas
    ventana_duplicado_venta_segundos: int = 120
    ventana_duplicado_anonimo_segundos: int = 5
    tolerancia_total_venta: float = 0.01
    eliminar_duplicados_logicos_venta: bool = True

    # Valores atipicos: reglas de negocio y metodos estadisticos
    estrategia_atipicos: str = "acotar"  # "acotar" o "eliminar"
    factor_iqr: float = 3.0
    umbral_z_mad: float = 6.0
    factor_extremo_serie_constante: float = 10.0
    min_muestras_estadistica: int = 10
    max_cantidad_venta: int = 100
    min_ratio_precio_catalogo: float = 0.1
    max_ratio_precio_catalogo: float = 5.0
    max_ratio_costo_precio: float = 2.0

    # Normalizacion de nombres de laboratorios y productos
    umbral_similitud_laboratorio: float = 0.86
    umbral_similitud_producto: float = 0.88
    equivalencias_laboratorios: dict[str, str] = field(default_factory=dict)
    equivalencias_productos: dict[str, str] = field(default_factory=dict)

    # Integridad referencial y reconciliacion
    recalcular_totales_venta: bool = True
    eliminar_ventas_sin_detalle: bool = False

    def __post_init__(self) -> None:
        if self.estrategia_atipicos not in ("acotar", "eliminar"):
            raise ValueError("estrategia_atipicos debe ser 'acotar' o 'eliminar'.")
        if not (0.5 <= self.umbral_similitud_laboratorio <= 1.0):
            raise ValueError("umbral_similitud_laboratorio debe estar entre 0.5 y 1.0.")
        if not (0.5 <= self.umbral_similitud_producto <= 1.0):
            raise ValueError("umbral_similitud_producto debe estar entre 0.5 y 1.0.")
        if self.ventana_duplicado_venta_segundos < 0 or self.ventana_duplicado_anonimo_segundos < 0:
            raise ValueError("Las ventanas de duplicado en segundos no pueden ser negativas.")
        if self.factor_iqr <= 0 or self.umbral_z_mad <= 0:
            raise ValueError("Los umbrales estadisticos deben ser positivos.")
