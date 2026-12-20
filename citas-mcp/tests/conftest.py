"""Fixtures compartidas para pruebas unitarias y de integración MCP con PostgreSQL real."""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import jwt
import psycopg
import pytest
import uvicorn
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from citas_mcp.app import construir_app_asgi
from citas_mcp.autenticacion import ValidadorJWT
from citas_mcp.base_datos import BaseDatosCitas
from citas_mcp.modelos import ZONA_GUATEMALA
from citas_mcp.servicio_citas import ServicioCitas
from tests.fake_calendar import CalendarioSimulado

TESTS_DIR = Path(__file__).resolve().parent
FECHA_RELOJ_BASE = datetime(2026, 12, 20, 10, 0, 0, tzinfo=ZONA_GUATEMALA)

CALENDARIO_FAKE_SUCURSAL_1 = "fake-cal-sucursal-1@group.calendar.google.com"
CALENDARIO_FAKE_SUCURSAL_2 = "fake-cal-sucursal-2@group.calendar.google.com"
CALENDARIO_FAKE_SUCURSAL_3 = "fake-cal-sucursal-3@group.calendar.google.com"


def _pg_host() -> str:
    return os.getenv("CITAS_PG_HOST", "citas-db")


def _pg_port() -> int:
    return int(os.getenv("CITAS_PG_PORT", "5432"))


def _pg_db() -> str:
    return os.getenv("POSTGRES_DB", "citas")


def _admin_dsn() -> str:
    user = os.getenv("POSTGRES_USER", "postgres")
    password = os.getenv("POSTGRES_PASSWORD", "")
    if not password:
        pytest.skip("POSTGRES_PASSWORD no está configurada para reiniciar fixtures en PostgreSQL.")
    return (
        f"host={_pg_host()} port={_pg_port()} dbname={_pg_db()} "
        f"user={user} password={password} options='-c timezone=America/Guatemala'"
    )


def _app_dsn() -> str:
    password = os.getenv("CITAS_APP_PASSWORD", "")
    if not password:
        pytest.skip("CITAS_APP_PASSWORD no está configurada para pruebas con robotin_citas.")
    return (
        f"host={_pg_host()} port={_pg_port()} dbname={_pg_db()} "
        f"user=robotin_citas password={password} options='-c timezone=America/Guatemala'"
    )


@pytest.fixture(scope="session")
def par_claves_rsa() -> tuple[str, str]:
    """Genera un par de claves RSA efímero en memoria solo para pruebas."""
    clave_privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = clave_privada.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = clave_privada.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


@pytest.fixture(scope="session")
def emitir_jwt(par_claves_rsa: tuple[str, str]) -> Callable[..., str]:
    priv_pem, _ = par_claves_rsa

    def _emitir(
        *,
        role: str = "cliente",
        sub: str = "usr-test-1",
        username: str = "usuario.prueba",
        cliente_id: Any = None,
        sucursal_id: Any = None,
        exp_delta_segundos: int = 3600,
        nbf_delta_segundos: int = 0,
        issuer: str | None = "robotin-mcp-client",
        jti: Any = None,
        headers_extra: dict[str, Any] | None = None,
        claims_extra: dict[str, Any] | None = None,
        omitir_campos: set[str] | None = None,
    ) -> str:
        ahora = datetime.now(timezone.utc)
        iat_ts = int(ahora.timestamp())
        payload: dict[str, Any] = {
            "sub": sub,
            "username": username,
            "role": role,
            "cliente_id": cliente_id,
            "sucursal_id": sucursal_id,
            "exp": int((ahora + timedelta(seconds=exp_delta_segundos)).timestamp()),
            "iat": iat_ts,
            "iss": issuer,
            "jti": str(uuid4()) if jti is None else jti,
            "nbf": int((ahora + timedelta(seconds=nbf_delta_segundos)).timestamp()),
        }
        if claims_extra:
            payload.update(claims_extra)
        for campo in omitir_campos or set():
            payload.pop(campo, None)

        headers: dict[str, Any] = {"alg": "RS256", "typ": "JWT"}
        if headers_extra:
            headers.update(headers_extra)
        return jwt.encode(payload, priv_pem, algorithm="RS256", headers=headers)

    return _emitir


@pytest.fixture(scope="session")
def validador_jwt(par_claves_rsa: tuple[str, str]) -> ValidadorJWT:
    _, pub_pem = par_claves_rsa
    return ValidadorJWT(
        public_key_pem=pub_pem,
        issuer="robotin-mcp-client",
    )


@pytest.fixture()
def datos_pg_limpios() -> Iterator[None]:
    """Reinicia agenda.cita con citas ficticias y configura calendarios simulados en sucursales 1 y 2.

    Las sucursales 3 y 4 mantienen sus marcadores oficiales REEMPLAZAR_calendario_N@...
    para verificar el manejo controlado de calendarios aún pendientes.
    """
    sql_datos = (TESTS_DIR / "datos_prueba.sql").read_text(encoding="utf-8")
    with psycopg.connect(_admin_dsn(), autocommit=True) as conn:
        conn.execute(sql_datos)
        conn.execute(
            """
            UPDATE agenda.horario_atencion
            SET calendario_google = CASE sucursal_id
              WHEN 1 THEN %s
              WHEN 2 THEN %s
              ELSE 'REEMPLAZAR_calendario_' || sucursal_id || '@group.calendar.google.com'
            END
            """,
            (CALENDARIO_FAKE_SUCURSAL_1, CALENDARIO_FAKE_SUCURSAL_2),
        )
    yield
    with psycopg.connect(_admin_dsn(), autocommit=True) as conn:
        conn.execute("TRUNCATE TABLE agenda.cita RESTART IDENTITY;")
        conn.execute(
            """
            UPDATE agenda.horario_atencion
            SET calendario_google = 'REEMPLAZAR_calendario_' || sucursal_id || '@group.calendar.google.com'
            """
        )


@pytest.fixture()
def db_citas(datos_pg_limpios: None) -> Iterator[BaseDatosCitas]:
    db = BaseDatosCitas(_app_dsn(), min_size=1, max_size=6)
    try:
        yield db
    finally:
        db.cerrar()


@pytest.fixture()
def calendario_simulado() -> CalendarioSimulado:
    return CalendarioSimulado()


@pytest.fixture()
def reloj_controlado() -> list[datetime]:
    return [FECHA_RELOJ_BASE]


@pytest.fixture()
def servicio_citas(
    db_citas: BaseDatosCitas,
    calendario_simulado: CalendarioSimulado,
    reloj_controlado: list[datetime],
) -> ServicioCitas:
    return ServicioCitas(
        db=db_citas,
        calendario=calendario_simulado,
        reloj=lambda: reloj_controlado[0],
    )


def _puerto_libre() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def servidor_mcp_http(
    servicio_citas: ServicioCitas,
    validador_jwt: ValidadorJWT,
) -> Iterator[str]:
    """Levanta el servidor MCP Streamable HTTP real en un puerto efímero local."""
    puerto = _puerto_libre()
    app = construir_app_asgi(
        servicio_citas=servicio_citas,
        validador_jwt=validador_jwt,
        allowed_origins=(
            "http://localhost:6274",
            "http://127.0.0.1:6274",
            "http://localhost:8501",
        ),
        json_response=True,
    )
    config = uvicorn.Config(app=app, host="127.0.0.1", port=puerto, log_level="warning")
    server = uvicorn.Server(config)
    hilo = threading.Thread(target=server.run, daemon=True)
    hilo.start()

    limite = time.monotonic() + 10.0
    while not server.started:
        if time.monotonic() > limite:
            raise RuntimeError("El servidor MCP de pruebas no inició a tiempo.")
        time.sleep(0.05)

    try:
        yield f"http://127.0.0.1:{puerto}/mcp"
    finally:
        server.should_exit = True
        hilo.join(timeout=5.0)
