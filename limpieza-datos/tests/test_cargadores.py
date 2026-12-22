"""Pruebas unitarias para configuracion por entorno y carga solo lectura desde PostgreSQL."""

from __future__ import annotations

import pytest

from limpieza_datos import (
    ConfiguracionPostgresql,
    TABLAS_ANALITICAS,
    cargar_desde_postgresql,
)


def test_configuracion_postgresql_desde_variables_discretas_y_ocultamiento_secretos():
    env = {
        "DB_HOST": "127.0.0.1",
        "DB_PORT": "5433",
        "DB_NAME": "robotin_farmacia",
        "DB_USER_GERENTE": "robotin_gerente",
        "DB_PASSWORD_GERENTE": "clave_temporal_ficticia",
        "DB_SCHEMA": "farmacia",
        "DB_SSLMODE": "disable",
    }
    cfg = ConfiguracionPostgresql.desde_entorno(env)

    assert cfg.host == "127.0.0.1"
    assert cfg.port == 5433
    assert cfg.dbname == "robotin_farmacia"
    assert cfg.user == "robotin_gerente"
    assert cfg.esquema == "farmacia"
    assert cfg.sslmode == "disable"
    assert "clave_temporal_ficticia" not in repr(cfg)

    params = cfg.parametros_conexion()
    assert params["options"] == "-c default_transaction_read_only=on"
    assert params["host"] == "127.0.0.1"
    assert params["port"] == 5433


def test_configuracion_postgresql_prioriza_dsn_para_cambiar_fuente_en_calificacion():
    env = {
        "FARMACIA_DB_DSN": "postgresql://usuario_eval:clave_eval@db.local:5435/calificacion",
        "FARMACIA_DB_SCHEMA": "farmacia",
    }
    cfg = ConfiguracionPostgresql.desde_entorno(env)

    assert "clave_eval" not in repr(cfg)
    params = cfg.parametros_conexion()
    assert params["conninfo"].startswith("postgresql://")
    assert params["options"] == "-c default_transaction_read_only=on"


def test_configuracion_postgresql_rechaza_parametros_faltantes_o_invalidos():
    with pytest.raises(ValueError):
        ConfiguracionPostgresql.desde_entorno({})

    with pytest.raises(ValueError):
        ConfiguracionPostgresql.desde_entorno(
            {"DB_NAME": "farmacia", "DB_USER": "u", "DB_PASSWORD": "p", "DB_PORT": "no_num"}
        )

    with pytest.raises(ValueError):
        ConfiguracionPostgresql.desde_entorno(
            {"DB_NAME": "farmacia", "DB_USER": "u", "DB_PASSWORD": "p", "DB_SCHEMA": "farmacia; DROP"}
        )


def test_cargar_desde_postgresql_omite_tablas_sin_permiso_de_lectura():
    consultas: list[str] = []

    class CursorPermisos:
        def __init__(self) -> None:
            self._ultima_tabla = ""
            self._es_check = False
            self.description = []

        def execute(self, sql: str, params=None) -> None:
            consultas.append(sql)
            if "has_table_privilege" in sql:
                self._es_check = True
                self._ultima_tabla = params[0]
            else:
                self._es_check = False
                self.description = [("laboratorio_id",), ("nombre",), ("tipo",)]

        def fetchone(self):
            return (self._ultima_tabla != '"farmacia"."usuario_app"',)

        def fetchall(self):
            return [(1, "BioSalud", "marca")]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    class ConexionFalsa:
        def cursor(self):
            return CursorPermisos()

    tablas = cargar_desde_postgresql(
        ConexionFalsa(),
        tablas=["laboratorio", "usuario_app"],
        esquema="farmacia",
        omitir_sin_permiso=True,
    )

    assert list(tablas.keys()) == ["laboratorio"]
    assert "usuario_app" not in TABLAS_ANALITICAS
    assert any('SELECT * FROM "farmacia"."laboratorio"' == q for q in consultas)
    assert not any("usuario_app" in q and q.startswith("SELECT *") for q in consultas)
