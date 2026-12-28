"""Pruebas de integración HTTP MCP reales para medicina-mcp (sin LLM)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import socket
import threading
import time
from typing import Any
import uuid

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import httpx
import jwt
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
import pytest
import uvicorn

from medicina_mcp.auth import ALLOWED_MEDICINA_ROLES, JWTAuthMiddleware
from medicina_mcp.config import Settings
from medicina_mcp.server import create_asgi_app


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _generate_rsa_pair() -> tuple[str, str]:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    priv_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    pub_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return priv_pem, pub_pem


def _sign_token(
    private_pem: str,
    *,
    role: str = "farmaceutico",
    sub: str = "2",
    username: str = "farm.zona10",
    cliente_id: int | None = None,
    sucursal_id: int | None = 2,
    exp_delta: timedelta = timedelta(minutes=10),
    nbf_delta: timedelta = timedelta(seconds=0),
    issuer: str = "robotin-auth",
) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": sub,
        "username": username,
        "role": role,
        "cliente_id": cliente_id,
        "sucursal_id": sucursal_id,
        "iss": issuer,
        "iat": int(now.timestamp()),
        "nbf": int((now + nbf_delta).timestamp()),
        "exp": int((now + exp_delta).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(
        payload,
        private_pem,
        algorithm="RS256",
        headers={"alg": "RS256", "typ": "JWT"},
    )


class _RunningServer:
    def __init__(self, app: Any, port: int) -> None:
        self.port = port
        self.url = f"http://127.0.0.1:{port}/mcp"
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if self._server.started:
                return
            time.sleep(0.05)
        raise RuntimeError("El servidor Uvicorn de pruebas no inició a tiempo.")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=5.0)


def _create_mock_db_mcp_app(public_pem: str, service_calls: list[dict[str, Any]]) -> Any:
    """Servidor MCP real simulando base-datos-mcp para verificar el flujo MCP-a-MCP."""
    db_mcp = FastMCP(
        name="mock-base-datos-mcp",
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    inventory_data = [
        {
            "producto": "Antigripal",
            "principio_activo": "paracetamol + fenilefrina",
            "presentacion": "sobres x 10",
            "sucursal": "Zona 1",
            "existencias": 30,
            "requiere_receta": False,
            "precio_venta": 35.0,
            "fecha": "2026-11-30",
        },
        {
            "producto": "Antigripal",
            "principio_activo": "paracetamol + fenilefrina",
            "presentacion": "sobres x 10",
            "sucursal": "Zona 10",
            "existencias": 0,
            "requiere_receta": False,
            "precio_venta": 35.0,
            "fecha": "2026-11-30",
        },
        {
            "producto": "Acetaminofén",
            "principio_activo": "paracetamol",
            "presentacion": "tabletas 500 mg x 24",
            "sucursal": "Zona 10",
            "existencias": 45,
            "requiere_receta": False,
            "precio_venta": 10.0,
            "fecha": "2026-11-30",
        },
        {
            "producto": "Ácido acetilsalicílico",
            "principio_activo": "acido acetilsalicilico",
            "presentacion": "tabletas 500 mg x 20",
            "sucursal": "Zona 10",
            "existencias": 28,
            "requiere_receta": False,
            "precio_venta": 12.0,
            "fecha": "2026-11-30",
        },
    ]

    @db_mcp.tool(name="listar_vistas")
    def listar_vistas() -> dict[str, Any]:
        return {"vistas": ["v_inventario_sucursal", "producto", "sucursal"]}

    @db_mcp.tool(name="describir_vista")
    def describir_vista(nombre: str) -> dict[str, Any]:
        if nombre == "v_inventario_sucursal":
            return {
                "columnas": [
                    {"nombre": "producto", "tipo": "text"},
                    {"nombre": "principio_activo", "tipo": "text"},
                    {"nombre": "presentacion", "tipo": "text"},
                    {"nombre": "sucursal", "tipo": "text"},
                    {"nombre": "existencias", "tipo": "int"},
                    {"nombre": "requiere_receta", "tipo": "bool"},
                    {"nombre": "precio_venta", "tipo": "numeric"},
                    {"nombre": "fecha", "tipo": "date"},
                ]
            }
        return {"columnas": []}

    @db_mcp.tool(name="consultar")
    def consultar(sql: str, limite: int = 100) -> dict[str, Any]:
        service_calls.append({"sql": sql, "limite": limite})
        sql_low = sql.lower()
        filtered = []
        for row in inventory_data:
            prod_low = row["producto"].lower()
            pa_low = row["principio_activo"].lower()
            prod_match = (
                f"%{prod_low}%" in sql_low
                or ("acetaminofen" in sql_low and "acetaminof" in prod_low)
                or (f"%{pa_low}%" in sql_low)
                or ("%acido%acetilsalicilico%" in sql_low and "acetilsalic" in prod_low)
            )
            suc_match = True
            if "zona 10" in sql_low:
                suc_match = row["sucursal"].lower() == "zona 10"
            elif "zona 1" in sql_low:
                suc_match = row["sucursal"].lower() == "zona 1"
            if prod_match and suc_match:
                filtered.append(row)
        return {"filas": filtered[:limite], "total": len(filtered[:limite])}

    return JWTAuthMiddleware(
        app=db_mcp.streamable_http_app(),
        verification_key=public_pem,
        algorithm="RS256",
        issuer="robotin-auth",
        allowed_roles=ALLOWED_MEDICINA_ROLES,
    )


@pytest.fixture(scope="module")
def env_servers() -> dict[str, Any]:
    priv_pem, pub_pem = _generate_rsa_pair()
    other_priv, _ = _generate_rsa_pair()

    service_calls: list[dict[str, Any]] = []
    db_port = _find_free_port()
    db_server = _RunningServer(_create_mock_db_mcp_app(pub_pem, service_calls), db_port)
    db_server.start()

    settings = Settings(
        HOST="127.0.0.1",
        PORT=_find_free_port(),
        JWT_ALGORITHM="RS256",
        JWT_PUBLIC_KEY=pub_pem,
        JWT_PRIVATE_KEY=priv_pem,
        JWT_ISSUER="robotin-auth",
        ALLOWED_ORIGINS="http://localhost:*,http://127.0.0.1:*",
        DB_MCP_URL=db_server.url,
    )
    med_port = _find_free_port()
    med_server = _RunningServer(create_asgi_app(settings=settings), med_port)
    med_server.start()

    try:
        yield {
            "med_url": med_server.url,
            "med_health": f"http://127.0.0.1:{med_port}/health",
            "priv_pem": priv_pem,
            "other_priv": other_priv,
            "service_calls": service_calls,
        }
    finally:
        med_server.stop()
        db_server.stop()


@asynccontextmanager
async def _mcp_session(url: str, token: str) -> AsyncIterator[ClientSession]:
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=15.0) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_s, write_s, _):
            async with ClientSession(read_s, write_s) as session:
                await session.initialize()
                yield session


def _extract_json(call_result: Any) -> dict[str, Any]:
    if getattr(call_result, "structuredContent", None):
        return dict(call_result.structuredContent)
    for item in call_result.content:
        if getattr(item, "text", None):
            return json.loads(item.text)
    raise AssertionError("La tool no devolvió contenido JSON.")


async def test_auth_y_origin_validation(env_servers: dict[str, Any]) -> None:
    med_url = env_servers["med_url"]
    priv_pem = env_servers["priv_pem"]
    other_priv = env_servers["other_priv"]

    async with httpx.AsyncClient(timeout=10.0) as client:
        health = await client.get(env_servers["med_health"])
        assert health.status_code == 200

        # Sin token -> 401
        resp_no_auth = await client.post(med_url, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        assert resp_no_auth.status_code == 401

        # Token firmado con otra llave -> 401
        bad_sig = _sign_token(other_priv, role="farmaceutico")
        resp_bad_sig = await client.post(
            med_url,
            headers={"Authorization": f"Bearer {bad_sig}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert resp_bad_sig.status_code == 401

        # Token expirado -> 401
        expired = _sign_token(priv_pem, role="farmaceutico", exp_delta=timedelta(minutes=-5))
        resp_exp = await client.post(
            med_url,
            headers={"Authorization": f"Bearer {expired}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert resp_exp.status_code == 401

        # Rol cliente no permitido en Medicina -> 403
        cliente_tok = _sign_token(priv_pem, role="cliente", sub="4", username="cliente15", cliente_id=15, sucursal_id=None)
        resp_cliente = await client.post(
            med_url,
            headers={"Authorization": f"Bearer {cliente_tok}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert resp_cliente.status_code == 403

        # Origin malicioso -> 403
        farm_tok = _sign_token(priv_pem, role="farmaceutico")
        resp_origin = await client.post(
            med_url,
            headers={"Authorization": f"Bearer {farm_tok}", "Origin": "https://evil.example.com"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize"},
        )
        assert resp_origin.status_code == 403


async def test_mcp_discovery_resources_y_prompts(env_servers: dict[str, Any]) -> None:
    token = _sign_token(env_servers["priv_pem"], role="gerente", sub="1", username="gerente", sucursal_id=None)
    async with _mcp_session(env_servers["med_url"], token) as session:
        tools = {t.name for t in (await session.list_tools()).tools}
        assert tools == {
            "diagnosticar",
            "recomendar_medicamento",
            "verificar_interacciones",
            "revisar_existencias",
            "sugerir_alternativa",
        }

        resources = {str(r.uri) for r in (await session.list_resources()).resources}
        assert "medicina://enfermedades" in resources
        assert "medicina://signos-alarma" in resources

        templates = {t.uriTemplate for t in (await session.list_resource_templates()).resourceTemplates}
        assert "medicina://medicamentos/{principio_activo}" in templates

        prompts = {p.name for p in (await session.list_prompts()).prompts}
        assert prompts == {"consulta_paciente", "revisar_tratamiento"}

        # Leer resource de enfermedades (12 enfermedades)
        enf_res = await session.read_resource("medicina://enfermedades")
        enf_data = json.loads(enf_res.contents[0].text)
        assert len(enf_data["enfermedades"]) == 12

        # Leer plantilla de medicamento por principio activo
        med_res = await session.read_resource("medicina://medicamentos/paracetamol")
        med_data = json.loads(med_res.contents[0].text)
        assert med_data["encontrado"] is True
        assert med_data["medicamentos"][0]["nombre"] == "Acetaminofén"

        # Leer signos de alarma
        alarma_res = await session.read_resource("medicina://signos-alarma")
        alarma_data = json.loads(alarma_res.contents[0].text)
        assert any(item["destino"] == "emergencias" for item in alarma_data["signos_alarma"])

        # Obtener prompt
        prompt_res = await session.get_prompt(
            "consulta_paciente",
            arguments={"sintomas": "fiebre y dolor de cuerpo", "edad": "30", "sucursal": "Zona 10"},
        )
        assert "diagnosticar" in prompt_res.messages[0].content.text


async def test_flujo_clinico_seguridad_y_encadenamiento_bd(env_servers: dict[str, Any]) -> None:
    token = _sign_token(env_servers["priv_pem"], role="farmaceutico")
    async with _mcp_session(env_servers["med_url"], token) as session:
        # 1. Diagnóstico + alergia a penicilina (Figura 3)
        diag = _extract_json(
            await session.call_tool(
                "diagnosticar",
                {
                    "sintomas": ["fiebre", "dolor de cuerpo"],
                    "edad": 30,
                    "peso_kg": 65.0,
                    "embarazo": False,
                    "alergias": ["alergica a la penicilina"],
                    "medicamentos_actuales": [],
                },
            )
        )
        assert diag["ok"] is True
        assert diag["diagnosticos"][0]["enfermedad_id"] == "gripe"
        assert diag["requiere_referencia"] is False

        # 2. Alergia a penicilina descarta amoxicilina en faringitis
        rec_faringitis = _extract_json(
            await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "Faringitis bacteriana",
                    "edad": 30,
                    "peso_kg": 65.0,
                    "embarazo": False,
                    "alergias": ["penicilina"],
                    "medicamentos_actuales": [],
                },
            )
        )
        assert rec_faringitis["recomendados"] == []
        assert any(d["medicamento_id"] == "amoxicilina" and d["motivo_tipo"] == "alergia" for d in rec_faringitis["descartados"])
        assert rec_faringitis["requiere_referencia"] is True

        # 3. Signo de alarma bloquea recomendación y refiere a emergencias
        rec_alarma = _extract_json(
            await session.call_tool(
                "recomendar_medicamento",
                {
                    "diagnostico": "Gripe",
                    "edad": 40,
                    "peso_kg": 75.0,
                    "embarazo": False,
                    "alergias": [],
                    "medicamentos_actuales": [],
                    "sintomas": ["fiebre", "dificultad para respirar"],
                },
            )
        )
        assert rec_alarma["recomendados"] == []
        assert rec_alarma["requiere_referencia"] is True
        assert rec_alarma["nivel_referencia"] == "emergencias"

        # 4. Entradas fuera de rango rechazadas con mensaje claro
        bad_age = _extract_json(
            await session.call_tool(
                "diagnosticar",
                {"sintomas": ["fiebre"], "edad": 180, "peso_kg": 70.0},
            )
        )
        assert bad_age["ok"] is False
        assert "edad" in bad_age["error"].lower()

        # 5. Interacciones
        inter = _extract_json(
            await session.call_tool("verificar_interacciones", {"medicamentos": ["Ibuprofeno", "Warfarina"]})
        )
        assert inter["hay_interacciones"] is True
        assert inter["interacciones"][0]["gravedad"] == "grave"

        # 6. Revisar existencias en Zona 10 para Antigripal (0 unidades) -> llama a mock base-datos-mcp vía MCP
        stock = _extract_json(
            await session.call_tool("revisar_existencias", {"medicamento": "Antigripal", "sucursal": "Zona 10"})
        )
        assert stock["ok"] is True
        assert stock["disponible"] is False
        assert len(env_servers["service_calls"]) >= 1

        # 7. Sugerir alternativa disponible en Zona 10 -> propone Acetaminofén con 45 existencias
        alt = _extract_json(
            await session.call_tool(
                "sugerir_alternativa",
                {
                    "medicamento": "Antigripal",
                    "sucursal": "Zona 10",
                    "edad": 30,
                    "peso_kg": 65.0,
                    "embarazo": False,
                    "alergias": ["penicilina"],
                    "medicamentos_actuales": [],
                },
            )
        )
        assert alt["ok"] is True
        assert any(a["medicamento_id"] == "acetaminofen" and a["existencias"] == 45 for a in alt["alternativas_disponibles"])


def test_build_inventory_sql_filtra_por_sucursal_id_numerico_y_por_nombre() -> None:
    from medicina_mcp.config import Settings
    from medicina_mcp.db_client import PharmacyDBClient

    client = PharmacyDBClient(Settings())
    schema_vista = {
        "view_names": ["vista_inventario_sucursal"],
        "view_columns": {
            "vista_inventario_sucursal": {
                "producto_id",
                "producto",
                "principio_activo",
                "presentacion",
                "requiere_receta",
                "precio_venta",
                "sucursal_id",
                "sucursal",
                "existencias",
                "fecha",
            }
        },
    }

    sql_id = client._build_inventory_sql(schema_vista, "Acetaminofén", "paracetamol", "2")
    assert '"sucursal_id" = 2' in sql_id
    assert "LIKE LOWER('%2%')" not in sql_id

    sql_prefijo = client._build_inventory_sql(schema_vista, "Antigripal", None, "Sucursal 2")
    assert '"sucursal_id" = 2' in sql_prefijo

    sql_nombre = client._build_inventory_sql(schema_vista, "Antigripal", None, "Zona 10")
    assert "LOWER(sucursal) LIKE LOWER('%Zona 10%')" in sql_nombre
    assert '"sucursal_id" =' not in sql_nombre

