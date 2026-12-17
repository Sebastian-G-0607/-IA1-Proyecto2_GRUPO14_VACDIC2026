"""Pruebas de integracion con cliente MCP"""

from __future__ import annotations

from contextlib import asynccontextmanager
import json

import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import McpError


@asynccontextmanager
async def _abrir_sesion_mcp(url: str, token: str):
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read_s, write_s, _):
            yield read_s, write_s


@pytest.mark.asyncio
async def test_http_rechaza_sin_token_invalido_expirado_y_origin_no_permitido(
    servidor_mcp_http: str, emitir_jwt
) -> None:
    payload_init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    }
    headers_base = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    async with httpx.AsyncClient() as http:
        # Sin token -> 401
        r_sin = await http.post(servidor_mcp_http, json=payload_init, headers=headers_base)
        assert r_sin.status_code == 401

        # Token alterado -> 401
        tok = emitir_jwt(role="cliente", cliente_id=101)
        tok_alterado = tok[:-3] + "xyz"
        r_alt = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={**headers_base, "Authorization": f"Bearer {tok_alterado}"},
        )
        assert r_alt.status_code == 401

        # Token expirado -> 401
        tok_exp = emitir_jwt(role="cliente", cliente_id=101, exp_delta_segundos=-60)
        r_exp = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={**headers_base, "Authorization": f"Bearer {tok_exp}"},
        )
        assert r_exp.status_code == 401

        # Token con nbf futuro -> 401
        tok_nbf = emitir_jwt(role="cliente", cliente_id=101, nbf_delta_segundos=300)
        r_nbf = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={**headers_base, "Authorization": f"Bearer {tok_nbf}"},
        )
        assert r_nbf.status_code == 401

        # Token con issuer incorrecto -> 401
        tok_iss = emitir_jwt(role="cliente", cliente_id=101, issuer="emisor-invalido")
        r_iss = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={**headers_base, "Authorization": f"Bearer {tok_iss}"},
        )
        assert r_iss.status_code == 401

        # Verificar respuesta JSON (json_response=True) con token válido
        r_ok = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={**headers_base, "Authorization": f"Bearer {tok}"},
        )
        assert r_ok.status_code == 200
        assert "application/json" in r_ok.headers.get("content-type", "")

        # Origin no permitido -> 403
        r_origin_malo = await http.post(
            servidor_mcp_http,
            json=payload_init,
            headers={
                **headers_base,
                "Authorization": f"Bearer {tok}",
                "Origin": "https://atacante.example",
            },
        )
        assert r_origin_malo.status_code == 403

        # CORS preflight OPTIONS desde Origin permitido (MCP Inspector) -> 204
        r_opt = await http.options(
            servidor_mcp_http,
            headers={"Origin": "http://localhost:6274"},
        )
        assert r_opt.status_code == 204
        assert r_opt.headers.get("access-control-allow-origin") == "http://localhost:6274"


@pytest.mark.asyncio
async def test_mcp_cliente_descubrimiento_ejecucion_y_bloqueos(
    servidor_mcp_http: str, emitir_jwt
) -> None:
    token = emitir_jwt(role="cliente", sub="cli-101", username="cli101", cliente_id=101)

    async with _abrir_sesion_mcp(servidor_mcp_http, token) as (read_s, write_s):
        async with ClientSession(read_s, write_s) as sesion:
            await sesion.initialize()

            # Descubrimiento de herramientas filtradas para cliente
            tools_res = await sesion.list_tools()
            nombres_tools = {t.name for t in tools_res.tools}
            assert nombres_tools == {
                "listar_servicios",
                "consultar_disponibilidad",
                "agendar_cita",
                "mis_citas",
                "cancelar_cita",
            }
            # Verificar anotaciones de herramientas mutadoras para confirmación
            por_nombre = {t.name: t for t in tools_res.tools}
            assert por_nombre["listar_servicios"].annotations.readOnlyHint is True
            assert por_nombre["agendar_cita"].annotations.readOnlyHint is False
            assert por_nombre["cancelar_cita"].annotations.readOnlyHint is False
            assert por_nombre["cancelar_cita"].annotations.destructiveHint is True

            # Descubrimiento de recursos y plantillas (cliente no ve plantilla de agenda)
            recursos = await sesion.list_resources()
            uris = {str(r.uri) for r in recursos.resources}
            assert uris == {"citas://servicios", "citas://politica-cancelacion"}

            plantillas = await sesion.list_resource_templates()
            assert plantillas.resourceTemplates == []

            # Descubrimiento de prompts (cliente solo ve agendar_guiado)
            prompts = await sesion.list_prompts()
            assert {p.name for p in prompts.prompts} == {"agendar_guiado"}

            # Leer recursos permitidos
            res_serv = await sesion.read_resource("citas://servicios")
            datos_serv = json.loads(res_serv.contents[0].text)
            assert datos_serv["total_servicios"] == 3
            assert "horarios_atencion" in datos_serv["servicios"][0]

            res_pol = await sesion.read_resource("citas://politica-cancelacion")
            datos_pol = json.loads(res_pol.contents[0].text)
            assert datos_pol["horas_minimas_anticipacion"] == 2

            # Obtener prompt permitido
            prompt_res = await sesion.get_prompt("agendar_guiado", {"servicio": "Consulta farmacéutica"})
            assert len(prompt_res.messages) == 1
            assert "confirmación" in prompt_res.messages[0].content.text.lower()

            # Ejecutar herramientas permitidas: listar_servicios, mis_citas, agendar_cita
            r_list = await sesion.call_tool("listar_servicios", {})
            assert r_list.isError is False
            assert json.loads(r_list.content[0].text)["total_servicios"] == 3

            r_mis = await sesion.call_tool("mis_citas", {})
            assert r_mis.isError is False
            datos_mis = json.loads(r_mis.content[0].text)
            assert datos_mis["total_citas"] == 2

            r_agendar = await sesion.call_tool(
                "agendar_cita",
                {
                    "servicio": 3,
                    "sucursal": 1,
                    "inicio": "2026-12-21T11:00:00-06:00",
                    "cliente_id": 999,
                },
            )
            assert r_agendar.isError is False
            cita_creada = json.loads(r_agendar.content[0].text)["cita"]
            assert cita_creada["cliente_id"] == 101

            # Ejecución directa (estilo MCP Inspector) de capacidades prohibidas para cliente
            r_prohibida = await sesion.call_tool(
                "agenda_sucursal", {"sucursal": 1, "fecha": "2026-12-21"}
            )
            assert r_prohibida.isError is True

            r_asist = await sesion.call_tool(
                "registrar_asistencia", {"cita_id": 1, "asistio": True}
            )
            assert r_asist.isError is True

            with pytest.raises(McpError):
                await sesion.read_resource("citas://agenda/1/2026-12-21")

            with pytest.raises(McpError):
                await sesion.get_prompt("resumen_agenda", {"sucursal": "1", "fecha": "2026-12-21"})


@pytest.mark.asyncio
async def test_mcp_farmaceutico_y_gerente_flujo_completo(
    servidor_mcp_http: str, emitir_jwt
) -> None:
    tok_farm = emitir_jwt(role="farmaceutico", sub="farm-1", username="farm1", sucursal_id=1)

    async with _abrir_sesion_mcp(servidor_mcp_http, tok_farm) as (read_s, write_s):
        async with ClientSession(read_s, write_s) as sesion:
            await sesion.initialize()

            tools = {t.name for t in (await sesion.list_tools()).tools}
            assert tools == {
                "listar_servicios",
                "consultar_disponibilidad",
                "agendar_cita",
                "cancelar_cita",
                "agenda_sucursal",
                "registrar_asistencia",
            }

            plantillas = {t.uriTemplate for t in (await sesion.list_resource_templates()).resourceTemplates}
            assert plantillas == {"citas://agenda/{sucursal}/{fecha}"}

            prompts = {p.name for p in (await sesion.list_prompts()).prompts}
            assert prompts == {"agendar_guiado", "resumen_agenda"}

            # Puede leer su agenda por herramienta y por recurso
            r_ag = await sesion.call_tool(
                "agenda_sucursal", {"sucursal": 1, "fecha": "2026-12-21"}
            )
            assert r_ag.isError is False
            assert json.loads(r_ag.content[0].text)["total_citas"] == 2

            res_ag = await sesion.read_resource("citas://agenda/1/2026-12-21")
            assert json.loads(res_ag.contents[0].text)["sucursal_id"] == 1

            # Bloqueo directo de otra sucursal (sucursal 2)
            r_otra = await sesion.call_tool(
                "agenda_sucursal", {"sucursal": 2, "fecha": "2026-12-21"}
            )
            assert r_otra.isError is True
            with pytest.raises(McpError):
                await sesion.read_resource("citas://agenda/2/2026-12-21")

            # Bloqueo de mis_citas para farmacéutico
            r_mis = await sesion.call_tool("mis_citas", {})
            assert r_mis.isError is True

            # Registro de asistencia exitoso en su sucursal
            r_asist = await sesion.call_tool(
                "registrar_asistencia", {"cita_id": 2, "asistio": True}
            )
            assert r_asist.isError is False
            assert json.loads(r_asist.content[0].text)["cita"]["estado"] == "completada"

    # Ahora verificar rol gerente (solo lectura global)
    tok_ger = emitir_jwt(role="gerente", sub="ger-1", username="ger1")
    async with _abrir_sesion_mcp(servidor_mcp_http, tok_ger) as (read_s, write_s):
        async with ClientSession(read_s, write_s) as sesion:
            await sesion.initialize()

            tools = {t.name for t in (await sesion.list_tools()).tools}
            assert tools == {
                "listar_servicios",
                "consultar_disponibilidad",
                "agenda_sucursal",
            }
            prompts = {p.name for p in (await sesion.list_prompts()).prompts}
            assert prompts == {"resumen_agenda"}

            # Puede leer agenda de cualquier sucursal
            res_s2 = await sesion.read_resource("citas://agenda/2/2026-12-21")
            assert json.loads(res_s2.contents[0].text)["total_citas"] == 2

            # Prompt resumen_agenda permitido; agendar_guiado prohibido
            p_ok = await sesion.get_prompt("resumen_agenda", {"sucursal": "2", "fecha": "2026-12-21"})
            assert "sucursal 2" in p_ok.messages[0].content.text.lower()
            with pytest.raises(McpError):
                await sesion.get_prompt("agendar_guiado", {"servicio": "Consulta farmacéutica"})

            # Bloqueo directo de herramientas de escritura
            r_agendar = await sesion.call_tool(
                "agendar_cita",
                {"servicio": 3, "sucursal": 1, "inicio": "2026-12-21T15:00:00-06:00", "cliente_id": 101},
            )
            assert r_agendar.isError is True

            r_canc = await sesion.call_tool("cancelar_cita", {"cita_id": 1})
            assert r_canc.isError is True

            r_asist = await sesion.call_tool(
                "registrar_asistencia", {"cita_id": 1, "asistio": True}
            )
            assert r_asist.isError is True
