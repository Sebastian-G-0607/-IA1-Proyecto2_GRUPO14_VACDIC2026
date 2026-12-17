"""Aplicación ASGI Streamable HTTP (/mcp) con validación JWT RS256 y Origin."""

from __future__ import annotations

import json
import logging
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.applications import Starlette
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from citas_mcp.autenticacion import (
    ValidadorJWT,
    establecer_usuario_actual,
    restablecer_usuario_actual,
    validar_origin,
)
from citas_mcp.base_datos import BaseDatosCitas
from citas_mcp.config import ConfiguracionServidor, cargar_configuracion
from citas_mcp.google_calendar import ClienteCalendario, GoogleCalendarClient
from citas_mcp.mcp_servidor import crear_servidor_mcp
from citas_mcp.modelos import ErrorAutenticacion
from citas_mcp.servicio_citas import ServicioCitas

logger = logging.getLogger(__name__)

_RUTAS_MCP = frozenset({"/mcp", "/mcp/"})


def _extraer_header(scope: Scope, nombre: bytes) -> str | None:
    objetivo = nombre.lower()
    for clave, valor in scope.get("headers", ()):
        if clave.lower() == objetivo:
            return valor.decode("latin-1")
    return None


def _headers_cors(origin: str | None) -> list[tuple[bytes, bytes]]:
    if not origin:
        return []
    return [
        (b"access-control-allow-origin", origin.encode("latin-1")),
        (b"access-control-allow-methods", b"GET, POST, DELETE, OPTIONS"),
        (
            b"access-control-allow-headers",
            b"Authorization, Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version",
        ),
        (b"access-control-expose-headers", b"Mcp-Session-Id"),
        (b"vary", b"Origin"),
    ]


async def _enviar_json(
    send: Send,
    status: int,
    cuerpo: dict[str, Any],
    *,
    headers_extra: list[tuple[bytes, bytes]] | None = None,
) -> None:
    payload = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(payload)).encode("ascii")),
    ]
    if headers_extra:
        headers.extend(headers_extra)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})


class MiddlewareSeguridadMCP:
    """Middleware ASGI puro compatible con Streamable HTTP / SSE (sin buffering)."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        validador_jwt: ValidadorJWT,
        allowed_origins: tuple[str, ...],
        session_manager: StreamableHTTPSessionManager,
    ) -> None:
        self._app = app
        self._validador_jwt = validador_jwt
        self._allowed_origins = allowed_origins
        self._session_manager = session_manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        ruta = scope.get("path", "")
        if ruta not in _RUTAS_MCP:
            await _enviar_json(send, 404, {"error": "Ruta no encontrada. Usa el endpoint /mcp."})
            return

        origin = _extraer_header(scope, b"origin")
        if not validar_origin(origin, self._allowed_origins):
            await _enviar_json(
                send,
                403,
                {"error": "El encabezado Origin no está permitido.", "codigo": "ORIGEN_NO_PERMITIDO"},
            )
            return

        cors = _headers_cors(origin)
        metodo = scope.get("method", "").upper()
        if metodo == "OPTIONS":
            await send({"type": "http.response.start", "status": 204, "headers": cors})
            await send({"type": "http.response.body", "body": b""})
            return

        authorization = _extraer_header(scope, b"authorization")
        try:
            usuario = self._validador_jwt.validar_encabezado_authorization(authorization)
        except ErrorAutenticacion as exc:
            headers_401 = [(b"www-authenticate", b'Bearer realm="robotin-citas-mcp"'), *cors]
            await _enviar_json(
                send,
                401,
                {"error": exc.mensaje, "codigo": exc.codigo},
                headers_extra=headers_401,
            )
            return

        async def send_con_cors(message: Message) -> None:
            if cors and message["type"] == "http.response.start":
                headers = list(message.get("headers", ()))
                existentes = {k.lower() for k, _ in headers}
                for clave, valor in cors:
                    if clave.lower() not in existentes:
                        headers.append((clave, valor))
                message = {**message, "headers": headers}
            await send(message)

        token_ctx = establecer_usuario_actual(usuario)
        try:
            await self._session_manager.handle_request(scope, receive, send_con_cors)
        finally:
            restablecer_usuario_actual(token_ctx)


def construir_app_asgi(
    *,
    servicio_citas: ServicioCitas,
    validador_jwt: ValidadorJWT,
    allowed_origins: tuple[str, ...],
    json_response: bool = True,
    on_shutdown: Any = None,
) -> ASGIApp:
    """Construye la aplicación ASGI con lifespan del StreamableHTTPSessionManager."""
    servidor_mcp = crear_servidor_mcp(servicio_citas)
    session_manager = StreamableHTTPSessionManager(
        app=servidor_mcp,
        stateless=True,
        json_response=json_response,
    )

    @asynccontextmanager
    async def lifespan(_app: Starlette):
        async with session_manager.run():
            logger.info("Servidor MCP de Citas iniciado en modo Streamable HTTP (/mcp).")
            try:
                yield
            finally:
                if on_shutdown is not None:
                    on_shutdown()
                logger.info("Servidor MCP de Citas detenido.")

    starlette_lifespan_app = Starlette(lifespan=lifespan)
    return MiddlewareSeguridadMCP(
        starlette_lifespan_app,
        validador_jwt=validador_jwt,
        allowed_origins=allowed_origins,
        session_manager=session_manager,
    )


def crear_aplicacion_desde_config(
    config: ConfiguracionServidor | None = None,
    *,
    calendario: ClienteCalendario | None = None,
) -> ASGIApp:
    cfg = config or cargar_configuracion()
    db = BaseDatosCitas(cfg.postgres_dsn)
    cliente_cal = calendario or GoogleCalendarClient(
        calendarios_por_sucursal=cfg.calendarios_por_sucursal,
        credentials_path=cfg.google_credentials_path,
        credentials_json=cfg.google_credentials_json,
    )
    servicio = ServicioCitas(
        db=db,
        calendario=cliente_cal,
        horas_minimas_cancelacion=cfg.horas_minimas_cancelacion,
    )
    validador = ValidadorJWT(
        public_key_pem=cfg.jwt_public_key_pem,
        issuer=cfg.jwt_issuer,
        audience=cfg.jwt_audience,
        leeway_seconds=cfg.jwt_leeway_seconds,
    )
    return construir_app_asgi(
        servicio_citas=servicio,
        validador_jwt=validador,
        allowed_origins=cfg.allowed_origins,
        json_response=cfg.mcp_json_response,
        on_shutdown=db.cerrar,
    )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    cfg = cargar_configuracion()
    app = crear_aplicacion_desde_config(cfg)
    uvicorn.run(app, host=cfg.mcp_host, port=cfg.mcp_port, log_level="info")


if __name__ == "__main__":
    main()
