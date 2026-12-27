"""Pruebas unitarias para configuracion externa y validacion del pipeline."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from robotin_pipeline.cli import main
from robotin_pipeline.config import (
    ConfiguracionPipeline,
    ErrorConfiguracionPipeline,
    cargar_configuracion,
)
from robotin_pipeline.orquestador import ORDEN_ETAPAS, ejecutar_pipeline


def test_cargar_configuracion_desde_entorno(tmp_path: Path) -> None:
    env = {
        "DATABASE_URL": "postgresql://robotin_gerente:clave@localhost:5433/robotin_farmacia",
        "FECHA_INICIO": "2025-01-01",
        "FECHA_CORTE": "2026-11-30",
        "HORIZONTE_SEMANAS": "6",
        "HORIZONTE_ABANDONO_DIAS": "45",
        "MODELO_PRONOSTICO": "ridge",
        "CLASIFICADOR_ABANDONO": "regresion_logistica",
        "UMBRAL_ABANDONO": "0.42",
        "REGLAS_MIN_SUPPORT": "0.02",
        "REGLAS_MIN_CONFIDENCE": "0.30",
        "REGLAS_MIN_LIFT": "1.2",
        "REGLAS_ALGORITMO": "apriori",
        "REPORTES_DIR": str(tmp_path / "rep"),
        "MODELS_DIR": str(tmp_path / "mod"),
        "SEMILLA": "99",
    }
    cfg = cargar_configuracion(environ=env, base_dir=tmp_path)

    assert cfg.fecha_inicio == date(2025, 1, 1)
    assert cfg.fecha_corte == date(2026, 11, 30)
    assert cfg.horizonte_semanas == 6
    assert cfg.horizonte_abandono_dias == 45
    assert cfg.modelo_pronostico == "ridge"
    assert cfg.clasificador_abandono == "regresion_logistica"
    assert cfg.umbral_abandono == pytest.approx(0.42)
    assert cfg.min_support == pytest.approx(0.02)
    assert cfg.min_confidence == pytest.approx(0.30)
    assert cfg.min_lift == pytest.approx(1.2)
    assert cfg.algoritmo_reglas == "apriori"
    assert cfg.semilla == 99
    resumen = cfg.resumen_seguro()
    assert "clave" not in json.dumps(resumen)
    assert resumen["fuente_datos"] == "postgresql://localhost:5433/robotin_farmacia"


def test_precedencia_cli_sobre_entorno_y_json(tmp_path: Path) -> None:
    cfg_json = tmp_path / "pipeline.json"
    cfg_json.write_text(
        json.dumps(
            {
                "database_url": "postgresql://u:p@host-json:5432/db_json",
                "horizonte_semanas": 8,
                "modelo_pronostico": "poisson",
                "semilla": 7,
            }
        ),
        encoding="utf-8",
    )
    env = {"HORIZONTE_SEMANAS": "5", "MODELO_PRONOSTICO": "ridge"}
    cfg = cargar_configuracion(
        overrides={"horizonte_semanas": 3},
        config_json=cfg_json,
        environ=env,
        base_dir=tmp_path,
    )
    assert cfg.horizonte_semanas == 3
    assert cfg.modelo_pronostico == "ridge"
    assert cfg.semilla == 7


@pytest.mark.parametrize(
    "overrides,mensaje",
    [
        ({"database_url": "mysql://u:p@localhost:3306/db"}, "postgresql://"),
        ({"fecha_inicio": "2026-12-01", "fecha_corte": "2026-01-01"}, "posterior"),
        ({"fecha_corte": "30-11-2026"}, "YYYY-MM-DD"),
        ({"horizonte_semanas": 0}, "horizonte_semanas"),
        ({"horizonte_abandono_dias": 2}, "horizonte_abandono_dias"),
        ({"modelo_pronostico": "red_neuronal"}, "modelo_pronostico"),
        ({"clasificador_abandono": "svm"}, "clasificador_abandono"),
        ({"umbral_abandono": 1.0}, "umbral_abandono"),
        ({"umbral_abandono": 0.0}, "umbral_abandono"),
        ({"min_support": 0.0}, "min_support"),
        ({"min_confidence": 1.5}, "min_confidence"),
        ({"min_lift": 0.5}, "min_lift"),
        ({"semilla": -1}, "semilla"),
    ],
)
def test_rechaza_parametros_invalidos(tmp_path: Path, overrides: dict, mensaje: str) -> None:
    base = {"database_url": "postgresql://u:p@localhost:5433/robotin_farmacia"}
    base.update(overrides)
    with pytest.raises(ErrorConfiguracionPipeline, match=mensaje):
        cargar_configuracion(overrides=base, environ={}, base_dir=tmp_path)


def test_falla_sin_fuente_de_datos(tmp_path: Path) -> None:
    with pytest.raises(ErrorConfiguracionPipeline, match="fuente de datos"):
        cargar_configuracion(environ={}, base_dir=tmp_path)


def test_cli_solo_validar_exitoso(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    codigo = main(
        [
            "--db-url",
            "postgresql://robotin_gerente:secreto@localhost:5433/robotin_farmacia",
            "--reportes-dir",
            str(tmp_path / "rep"),
            "--models-dir",
            str(tmp_path / "mod"),
            "--solo-validar",
        ]
    )
    assert codigo == 0
    salida = json.loads(capsys.readouterr().out)
    assert salida["horizonte_semanas"] == 4
    assert salida["horizonte_abandono_dias"] == 60
    assert "secreto" not in json.dumps(salida)


def test_orquestador_respeta_orden_estricto_de_etapas(tmp_path: Path) -> None:
    cfg = ConfiguracionPipeline(
        database_url="postgresql://robotin_gerente:p@localhost:5433/robotin_farmacia",
        reportes_dir=tmp_path / "rep",
        models_dir=tmp_path / "mod",
    )
    traza: list[str] = []

    def crear_etapa(nombre: str):
        def _run(_cfg, _res):
            traza.append(nombre)
            return {"ok": True}, {"etapa": nombre}

        return _run

    # Se pasan en orden invertido para verificar que el orquestador impone ORDEN_ETAPAS
    personalizadas = {nombre: crear_etapa(nombre) for nombre in reversed(ORDEN_ETAPAS)}
    res = ejecutar_pipeline(cfg, etapas_personalizadas=personalizadas)
    assert res.orden_ejecutado == list(ORDEN_ETAPAS)
    assert traza == list(ORDEN_ETAPAS)
