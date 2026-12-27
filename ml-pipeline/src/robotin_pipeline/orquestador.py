"""Orquestador principal del pipeline parametrizado de analitica y modelos."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable

from robotin_pipeline.config import ConfiguracionPipeline
from robotin_pipeline.etapa_abandono import ejecutar_etapa_abandono
from robotin_pipeline.etapa_limpieza import ejecutar_etapa_limpieza
from robotin_pipeline.etapa_pronostico import ejecutar_etapa_pronostico
from robotin_pipeline.etapa_reglas import ejecutar_etapa_reglas
from robotin_pipeline.publicador import publicar_modelos_atomico
from robotin_pipeline.reportes import generar_reportes_pipeline

ORDEN_ETAPAS: tuple[str, ...] = (
    "limpieza",
    "pronostico",
    "abandono",
    "reglas",
    "publicacion",
    "reportes",
)


@dataclass(frozen=True)
class ResultadoEtapa:
    """Resumen y metricas de ejecucion de una etapa individual."""

    nombre: str
    duracion_segundos: float
    estado: str
    detalle: dict[str, Any] = field(default_factory=dict)


@dataclass
class ResultadoPipeline:
    """Resultado consolidado de la ejecucion completa del pipeline."""

    configuracion: ConfiguracionPipeline
    etapas: list[ResultadoEtapa] = field(default_factory=list)
    duracion_total_segundos: float = 0.0
    resultados: dict[str, Any] = field(default_factory=dict)

    @property
    def orden_ejecutado(self) -> list[str]:
        return [etapa.nombre for etapa in self.etapas]


def _ejecutar_etapa(
    nombre: str,
    funcion: Callable[[], tuple[Any, dict[str, Any]]],
    resultados: dict[str, Any],
    etapas: list[ResultadoEtapa],
) -> Any:
    inicio = time.perf_counter()
    salida, detalle = funcion()
    duracion = round(time.perf_counter() - inicio, 4)
    resultados[nombre] = salida
    etapas.append(
        ResultadoEtapa(
            nombre=nombre,
            duracion_segundos=duracion,
            estado="ok",
            detalle=detalle,
        )
    )
    return salida


def _etapas_por_defecto(
    config: ConfiguracionPipeline,
    etapas_acumuladas: list[ResultadoEtapa],
) -> dict[str, Callable[[ConfiguracionPipeline, dict[str, Any]], tuple[Any, dict[str, Any]]]]:
    mapa: dict[str, Callable[[ConfiguracionPipeline, dict[str, Any]], tuple[Any, dict[str, Any]]]] = {
        "limpieza": lambda cfg, _res: ejecutar_etapa_limpieza(cfg),
        "pronostico": lambda cfg, res: ejecutar_etapa_pronostico(res["limpieza"].tablas_limpias, cfg),
        "abandono": lambda cfg, res: ejecutar_etapa_abandono(res["limpieza"].tablas_limpias, cfg),
        "reglas": lambda cfg, res: ejecutar_etapa_reglas(res["limpieza"].tablas_limpias, cfg),
    }
    if config.publicar_modelos:
        mapa["publicacion"] = lambda cfg, res: publicar_modelos_atomico(
            cfg.models_dir,
            res["abandono"],
            res["reglas"],
        )
    if config.generar_reportes:
        mapa["reportes"] = lambda cfg, res: generar_reportes_pipeline(
            cfg,
            res["limpieza"],
            res["pronostico"],
            res["abandono"],
            res["reglas"],
            [
                {
                    "nombre": etapa.nombre,
                    "estado": etapa.estado,
                    "duracion_segundos": etapa.duracion_segundos,
                }
                for etapa in etapas_acumuladas
            ],
        )
    return mapa


def ejecutar_pipeline(
    config: ConfiguracionPipeline,
    *,
    etapas_personalizadas: dict[str, Callable[[ConfiguracionPipeline, dict[str, Any]], tuple[Any, dict[str, Any]]]] | None = None,
) -> ResultadoPipeline:
    """Valida configuracion y ejecuta las etapas del pipeline en orden estricto."""
    config.validar()
    inicio_total = time.perf_counter()
    etapas: list[ResultadoEtapa] = []
    resultados: dict[str, Any] = {}

    mapa_etapas = (
        etapas_personalizadas
        if etapas_personalizadas is not None
        else _etapas_por_defecto(config, etapas)
    )

    for nombre in ORDEN_ETAPAS:
        if nombre not in mapa_etapas:
            continue
        fn = mapa_etapas[nombre]
        _ejecutar_etapa(nombre, lambda f=fn: f(config, resultados), resultados, etapas)

    return ResultadoPipeline(
        configuracion=config,
        etapas=etapas,
        duracion_total_segundos=round(time.perf_counter() - inicio_total, 4),
        resultados=resultados,
    )
