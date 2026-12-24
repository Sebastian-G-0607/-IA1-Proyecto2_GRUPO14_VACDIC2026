from __future__ import annotations

import asyncio
import inspect
import re
import socket
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from robotin.auth.service import AuthSession
from robotin.config.settings import MCPServerEndpoint, Settings, get_settings
from robotin.utils.logger import get_logger


def run_async_sync(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


@dataclass(frozen=True)
class CardState:
    key: str
    label: str
    description: str
    url: str
    connected: bool
    status: str
    status_text: str
    tool_names: list[str]
    resource_uris: list[str]
    prompt_names: list[str]
    error_detail: str = ""


@dataclass(frozen=True)
class RegisteredTool:
    name: str
    qualified_name: str
    tarjeta_key: str
    tarjeta_label: str
    requires_confirmation: bool
    mode: str
    tool: BaseTool


@dataclass(frozen=True)
class ResourceSpec:
    card_key: str
    card_label: str
    uri_template: str
    parameters: list[str]


@dataclass(frozen=True)
class PromptArgField:
    name: str
    label: str
    placeholder: str
    required: bool = True


@dataclass(frozen=True)
class PromptSpec:
    card_key: str
    card_label: str
    name: str
    title: str
    description: str
    arguments: list[PromptArgField] = field(default_factory=list)


PROMPT_CATALOG_METADATA: dict[str, tuple[str, str, list[PromptArgField]]] = {
    "consulta_paciente": (
        "Consulta clínica de paciente",
        "Evalúa síntomas, signos de alarma y opciones terapéuticas disponibles en sucursal.",
        [
            PromptArgField("sintomas", "Síntomas principales", "Describe los síntomas y duración"),
            PromptArgField("edad", "Edad del paciente", "Ej. 35"),
            PromptArgField("sucursal", "Sucursal a consultar", "Ej. Sucursal Zona 10"),
        ],
    ),
    "revisar_tratamiento": (
        "Revisión de interacciones de tratamiento",
        "Analiza seguridad farmacológica e interacciones entre medicamentos concomitantes.",
        [
            PromptArgField("medicamentos_actuales", "Medicamentos actuales", "Lista de medicamentos separados por coma"),
        ],
    ),
    "atencion_cliente": (
        "Atención comercial a cliente",
        "Orienta sobre disponibilidad, precios vigentes y políticas de servicio.",
        [
            PromptArgField("pregunta", "Pregunta del cliente", "Consulta sobre precios, productos o políticas"),
        ],
    ),
    "comparar_productos": (
        "Comparativa de productos",
        "Compara presentación, principio activo, precio y requerimiento de receta entre dos opciones.",
        [
            PromptArgField("producto_a", "Primer producto", "Nombre del primer producto"),
            PromptArgField("producto_b", "Segundo producto", "Nombre del segundo producto"),
        ],
    ),
    "plan_de_campanas": (
        "Diseño de campaña comercial",
        "Construye propuestas promocionales basadas en segmentos de clientes.",
        [
            PromptArgField("mes", "Mes del plan", "Ej. Enero 2027"),
        ],
    ),
    "explicar_segmentacion": (
        "Explicación ejecutiva de segmentación",
        "Resume hallazgos de clústeres de clientes para toma de decisiones gerenciales.",
        [],
    ),
    "plan_de_retencion": (
        "Plan de retención por riesgo de abandono",
        "Identifica clientes con alta probabilidad de abandono y sugiere acciones preventivas.",
        [
            PromptArgField(
                "segmento_id",
                "ID de segmento (opcional, 1..k)",
                "Dejar vacío para evaluar todos",
                required=False,
            ),
        ],
    ),
    "pregunta_a_sql": (
        "Consulta analítica asistida por vistas",
        "Traduce una pregunta operativa a una consulta SELECT sobre las vistas autorizadas.",
        [
            PromptArgField(
                "pregunta",
                "Pregunta de negocio",
                "Describe la pregunta a responder con datos de la farmacia",
            ),
        ],
    ),
    "agendar_guiado": (
        "Agendamiento guiado de servicio clínico",
        "Verifica disponibilidad de horarios y prepara el registro de cita con confirmación.",
        [
            PromptArgField(
                "servicio",
                "Servicio clínico",
                "Ej. vacunacion, presion, glucosa, asesoria",
            ),
        ],
    ),
    "resumen_agenda": (
        "Resumen operativo de agenda diaria",
        "Consolida las citas programadas y pendientes de asistencia en una sucursal.",
        [
            PromptArgField("sucursal", "Sucursal (ID)", "ID de sucursal"),
            PromptArgField("fecha", "Fecha (YYYY-MM-DD)", "YYYY-MM-DD"),
        ],
    ),
}


def _is_endpoint_reachable(url: str, timeout: float = 0.35) -> bool:
    parsed = urlparse(url)
    host = parsed.hostname
    if not host:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    effective_timeout = timeout if host in {"localhost", "127.0.0.1", "::1"} else min(max(timeout, 1.0), 2.0)
    try:
        with socket.create_connection((host, port), timeout=effective_timeout):
            return True
    except OSError:
        return False


class RobotinMCPClient:
    def __init__(self, auth_session: AuthSession, settings: Settings | None = None) -> None:
        self.auth_session = auth_session
        self.settings = settings or get_settings()
        self.role = auth_session.user.rol
        self._endpoints: dict[str, MCPServerEndpoint] = self.settings.get_mcp_endpoints()
        self._allowed_cards: dict[str, dict[str, list[str]]] = self.settings.get_allowed_cards(self.role)
        self._registered_tools: dict[str, RegisteredTool] = {}
        self._discovered_resources: dict[str, list[ResourceSpec]] = {}
        self._discovered_prompts: dict[str, list[PromptSpec]] = {}
        self._card_states: list[CardState] = []
        self.refresh_connections()

    def build_multiserver_config(self, card_keys: list[str] | None = None) -> dict[str, dict[str, Any]]:
        selected_keys = card_keys if card_keys is not None else list(self._endpoints.keys())
        headers = {
            "Authorization": f"Bearer {self.auth_session.access_token}",
        }
        server_map: dict[str, dict[str, Any]] = {}
        for key in selected_keys:
            endpoint = self._endpoints.get(key)
            if endpoint is None:
                continue
            server_map[key] = {
                "transport": "streamable_http",
                "url": endpoint.url,
                "headers": headers,
            }
        return server_map

    async def _fetch_remote_server_tools(self, card_key: str) -> list[BaseTool]:
        cfg = self.build_multiserver_config([card_key])
        client = MultiServerMCPClient(cfg)
        get_tools_fn = getattr(client, "get_tools", None)
        if get_tools_fn is not None and inspect.iscoroutinefunction(get_tools_fn):
            return list(await get_tools_fn())
        async with client as active_client:
            result = active_client.get_tools()
            if inspect.isawaitable(result):
                return list(await result)
            return list(result)

    async def _discover_remote_capabilities(
        self, card_key: str
    ) -> tuple[list[str], list[dict[str, Any]]]:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        endpoint = self._endpoints[card_key]
        headers = {"Authorization": f"Bearer {self.auth_session.access_token}"}
        resource_uris: list[str] = []
        prompts_raw: list[dict[str, Any]] = []

        async with streamablehttp_client(endpoint.url, headers=headers) as transport:
            read_stream, write_stream = transport[0], transport[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                try:
                    res_result = await session.list_resources()
                    for item in getattr(res_result, "resources", []) or []:
                        uri = str(getattr(item, "uri", "") or "").strip()
                        if uri and uri not in resource_uris:
                            resource_uris.append(uri)
                except Exception:
                    pass

                try:
                    tpl_result = await session.list_resource_templates()
                    for item in getattr(tpl_result, "resourceTemplates", []) or []:
                        uri_tpl = str(getattr(item, "uriTemplate", "") or "").strip()
                        if uri_tpl and uri_tpl not in resource_uris:
                            resource_uris.append(uri_tpl)
                except Exception:
                    pass

                try:
                    prompts_result = await session.list_prompts()
                    for item in getattr(prompts_result, "prompts", []) or []:
                        p_name = str(getattr(item, "name", "") or "").strip()
                        if not p_name:
                            continue
                        raw_args: list[dict[str, Any]] = []
                        for arg in getattr(item, "arguments", []) or []:
                            arg_name = str(getattr(arg, "name", "") or "").strip()
                            if not arg_name:
                                continue
                            raw_args.append(
                                {
                                    "name": arg_name,
                                    "description": str(getattr(arg, "description", "") or "").strip(),
                                    "required": bool(getattr(arg, "required", False)),
                                }
                            )
                        prompts_raw.append(
                            {
                                "name": p_name,
                                "title": str(getattr(item, "title", "") or "").strip(),
                                "description": str(getattr(item, "description", "") or "").strip(),
                                "arguments": raw_args,
                            }
                        )
                except Exception:
                    pass

        return resource_uris, prompts_raw

    def _build_prompt_spec(
        self,
        card_key: str,
        card_label: str,
        remote_prompt: dict[str, Any],
    ) -> PromptSpec:
        prompt_name = remote_prompt["name"]
        meta = PROMPT_CATALOG_METADATA.get(prompt_name)
        meta_fields_by_name: dict[str, PromptArgField] = {}
        if meta is not None:
            title, desc, meta_fields = meta
            meta_fields_by_name = {f.name: f for f in meta_fields}
        else:
            title = remote_prompt.get("title") or prompt_name.replace("_", " ").capitalize()
            desc = remote_prompt.get("description") or "Plantilla guiada de consulta para esta tarjeta."

        fields: list[PromptArgField] = []
        for raw_arg in remote_prompt.get("arguments", []):
            arg_name = raw_arg["name"]
            meta_arg = meta_fields_by_name.get(arg_name)
            if meta_arg is not None:
                fields.append(
                    PromptArgField(
                        name=arg_name,
                        label=meta_arg.label,
                        placeholder=meta_arg.placeholder,
                        required=raw_arg["required"],
                    )
                )
            else:
                arg_label = arg_name.replace("_", " ").capitalize()
                if not raw_arg["required"]:
                    arg_label = f"{arg_label} (opcional)"
                fields.append(
                    PromptArgField(
                        name=arg_name,
                        label=arg_label,
                        placeholder=raw_arg.get("description") or "",
                        required=raw_arg["required"],
                    )
                )

        return PromptSpec(
            card_key=card_key,
            card_label=card_label,
            name=prompt_name,
            title=title,
            description=desc,
            arguments=fields,
        )

    def refresh_connections(self) -> None:
        logger = get_logger()
        registered: dict[str, RegisteredTool] = {}
        discovered_resources: dict[str, list[ResourceSpec]] = {}
        discovered_prompts: dict[str, list[PromptSpec]] = {}
        states: list[CardState] = []

        for card_key, permissions in self._allowed_cards.items():
            endpoint = self._endpoints.get(card_key)
            if endpoint is None:
                continue

            allowed_tool_names = list(permissions.get("tools", []))
            allowed_resources = list(permissions.get("resources", []))
            allowed_prompts = list(permissions.get("prompts", []))

            connected = False
            status = "error"
            status_text = "Sin conexión"
            error_detail = ""
            loaded_for_card: list[str] = []
            card_resource_specs: list[ResourceSpec] = []
            card_prompt_specs: list[PromptSpec] = []

            if not _is_endpoint_reachable(endpoint.url, timeout=0.35):
                error_detail = f"No se pudo conectar con {endpoint.url}"
            else:
                try:
                    remote_tools = run_async_sync(self._fetch_remote_server_tools(card_key))
                    remote_by_name = {t.name: t for t in remote_tools}
                    for t_name in allowed_tool_names:
                        matched = remote_by_name.get(t_name) or remote_by_name.get(f"{card_key}.{t_name}")
                        if matched is not None:
                            registered[t_name] = RegisteredTool(
                                name=t_name,
                                qualified_name=f"{card_key}.{t_name}",
                                tarjeta_key=card_key,
                                tarjeta_label=endpoint.label,
                                requires_confirmation=self.settings.requires_confirmation(card_key, t_name),
                                mode="mcp",
                                tool=matched,
                            )
                            loaded_for_card.append(t_name)

                    remote_resource_uris, remote_prompts = run_async_sync(
                        self._discover_remote_capabilities(card_key)
                    )
                    remote_resource_set = set(remote_resource_uris)
                    for uri in allowed_resources:
                        if uri in remote_resource_set:
                            params = re.findall(r"\{([a-zA-Z0-9_]+)\}", uri)
                            card_resource_specs.append(
                                ResourceSpec(
                                    card_key=card_key,
                                    card_label=endpoint.label,
                                    uri_template=uri,
                                    parameters=params,
                                )
                            )

                    remote_prompts_by_name = {p["name"]: p for p in remote_prompts}
                    for prompt_name in allowed_prompts:
                        remote_prompt = remote_prompts_by_name.get(prompt_name)
                        if remote_prompt is not None:
                            card_prompt_specs.append(
                                self._build_prompt_spec(card_key, endpoint.label, remote_prompt)
                            )

                    count = len(loaded_for_card)
                    if allowed_tool_names and count == 0:
                        connected = False
                        status = "warning"
                        status_text = "Sin herramientas disponibles"
                        error_detail = "El servidor respondió pero no expuso herramientas autorizadas para este rol."
                        logger.log(
                            role=self.role,
                            message=f"Servidor MCP '{endpoint.label}' sin herramientas autorizadas",
                            tool=card_key,
                            error=error_detail,
                        )
                    else:
                        connected = True
                        status = "ok"
                        unit = "herramienta" if count == 1 else "herramientas"
                        status_text = f"OK ({count} {unit})"
                except Exception as exc:
                    connected = False
                    status = "error"
                    status_text = "Error de conexión"
                    error_detail = str(exc)
                    logger.log(
                        role=self.role,
                        message=f"Error al conectar con servidor MCP '{endpoint.label}'",
                        tool=card_key,
                        error=error_detail,
                    )

            discovered_resources[card_key] = card_resource_specs
            discovered_prompts[card_key] = card_prompt_specs

            states.append(
                CardState(
                    key=card_key,
                    label=endpoint.label,
                    description=endpoint.description,
                    url=endpoint.url,
                    connected=connected,
                    status=status,
                    status_text=status_text,
                    tool_names=loaded_for_card,
                    resource_uris=[r.uri_template for r in card_resource_specs],
                    prompt_names=[p.name for p in card_prompt_specs],
                    error_detail=error_detail,
                )
            )

        self._registered_tools = registered
        self._discovered_resources = discovered_resources
        self._discovered_prompts = discovered_prompts
        self._card_states = states

    def get_card_states(self) -> list[CardState]:
        return list(self._card_states)

    def get_tools(self) -> list[BaseTool]:
        return [entry.tool for entry in self._registered_tools.values()]

    def get_registered_tool(self, tool_name: str) -> RegisteredTool | None:
        if tool_name in self._registered_tools:
            return self._registered_tools[tool_name]
        if "." in tool_name:
            short_name = tool_name.split(".", 1)[1]
            return self._registered_tools.get(short_name)
        return None

    def requires_confirmation(self, tool_name: str) -> bool:
        reg = self.get_registered_tool(tool_name)
        if reg is not None:
            return reg.requires_confirmation
        return tool_name in self.settings.get_confirmation_tools()

    def get_allowed_resources(self, only_connected: bool = True) -> list[ResourceSpec]:
        specs: list[ResourceSpec] = []
        for state in self._card_states:
            if only_connected and not state.connected:
                continue
            specs.extend(self._discovered_resources.get(state.key, []))
        return specs

    async def _read_remote_resource(self, card_key: str, uri: str) -> str:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        endpoint = self._endpoints[card_key]
        headers = {"Authorization": f"Bearer {self.auth_session.access_token}"}
        async with streamablehttp_client(endpoint.url, headers=headers) as transport:
            read_stream, write_stream = transport[0], transport[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                response = await session.read_resource(uri)
                chunks: list[str] = []
                for item in getattr(response, "contents", []):
                    text_val = getattr(item, "text", None)
                    if text_val:
                        chunks.append(str(text_val))
                return "\n".join(chunks) if chunks else str(response)

    def read_resource(self, card_key: str, resolved_uri: str) -> str:
        card = next((c for c in self._card_states if c.key == card_key), None)
        if card is None:
            raise PermissionError("Tarjeta no autorizada para el rol actual.")
        if not card.connected:
            raise ConnectionError(
                f"El servicio {card.label} no está conectado ({card.status_text})."
            )
        try:
            return run_async_sync(self._read_remote_resource(card_key, resolved_uri))
        except Exception as exc:
            raise ConnectionError(f"No fue posible leer el recurso {resolved_uri}: {exc}") from exc

    def get_allowed_prompts(self, only_connected: bool = True) -> list[PromptSpec]:
        prompts: list[PromptSpec] = []
        for state in self._card_states:
            if only_connected and not state.connected:
                continue
            prompts.extend(self._discovered_prompts.get(state.key, []))
        return prompts

    async def _fetch_remote_prompt(self, card_key: str, prompt_name: str, arguments: dict[str, str]) -> str:
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client

        endpoint = self._endpoints[card_key]
        headers = {"Authorization": f"Bearer {self.auth_session.access_token}"}
        async with streamablehttp_client(endpoint.url, headers=headers) as transport:
            read_stream, write_stream = transport[0], transport[1]
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.get_prompt(prompt_name, arguments=arguments)
                texts: list[str] = []
                for msg in getattr(result, "messages", []):
                    content = getattr(msg, "content", None)
                    text_val = getattr(content, "text", None)
                    if text_val:
                        texts.append(str(text_val))
                return "\n".join(texts) if texts else str(result)

    def _sanitize_prompt_arguments(
        self,
        prompt_name: str,
        arguments: dict[str, str],
        card_key: str | None = None,
    ) -> dict[str, str]:
        fields: list[PromptArgField] | None = None
        if card_key is not None:
            matched = next(
                (p for p in self._discovered_prompts.get(card_key, []) if p.name == prompt_name),
                None,
            )
            if matched is not None:
                fields = matched.arguments
        if fields is None:
            meta = PROMPT_CATALOG_METADATA.get(prompt_name)
            if meta is None:
                return {k: str(v).strip() for k, v in arguments.items() if str(v).strip()}
            fields = meta[2]

        field_map = {f.name: f for f in fields}
        sanitized: dict[str, str] = {}
        missing: list[str] = []

        for field_spec in fields:
            raw_val = arguments.get(field_spec.name)
            val = "" if raw_val is None else str(raw_val).strip()
            if not val:
                if field_spec.required:
                    missing.append(field_spec.label)
                continue
            sanitized[field_spec.name] = val

        for key, raw_val in arguments.items():
            if key in field_map:
                continue
            val = "" if raw_val is None else str(raw_val).strip()
            if val:
                sanitized[key] = val

        if missing:
            raise ValueError(f"Completa los campos requeridos: {', '.join(missing)}.")
        return sanitized

    def render_prompt(self, card_key: str, prompt_name: str, arguments: dict[str, str]) -> str:
        card = next((c for c in self._card_states if c.key == card_key), None)
        if card is None or prompt_name not in card.prompt_names:
            raise PermissionError("Plantilla no autorizada para el rol actual.")
        if not card.connected:
            raise ConnectionError(
                f"El servicio {card.label} no está conectado ({card.status_text})."
            )
        sanitized_args = self._sanitize_prompt_arguments(prompt_name, arguments, card_key=card_key)
        try:
            return run_async_sync(self._fetch_remote_prompt(card_key, prompt_name, sanitized_args))
        except Exception as exc:
            raise ConnectionError(f"No fue posible obtener la plantilla '{prompt_name}': {exc}") from exc
