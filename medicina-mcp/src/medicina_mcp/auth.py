"""Middleware ASGI de validación Origin y JWT (RS256/HS256) para medicina-mcp."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
import json
from typing import Any, Literal

import jwt
from jwt import InvalidTokenError
from starlette.types import ASGIApp, Receive, Scope, Send

Role = Literal["cliente", "farmaceutico", "gerente"]
VALID_ROLES: frozenset[str] = frozenset({"cliente", "farmaceutico", "gerente"})
ALLOWED_MEDICINA_ROLES: frozenset[str] = frozenset({"farmaceutico", "gerente"})


@dataclass(frozen=True)
class AuthClaims:
    """Identidad autenticada extraída exclusivamente del JWT validado."""

    sub: str
    username: str
    role: Role
    cliente_id: int | None = None
    sucursal_id: int | None = None
    iss: str | None = None
    jti: str | None = None


_current_claims: ContextVar[AuthClaims | None] = ContextVar("medicina_mcp_claims", default=None)


def get_current_claims() -> AuthClaims | None:
    """Devuelve las credenciales verificadas del contexto actual."""
    return _current_claims.get()


def is_origin_allowed(origin: str | None, allowed_patterns: list[str]) -> bool:
    """Valida el encabezado Origin cuando está presente en la solicitud."""
    if not origin:
        return True
    for pattern in allowed_patterns:
        if pattern == "*" or origin == pattern:
            return True
        if pattern.endswith(":*"):
            prefix = pattern[:-2]
            if origin == prefix or origin.startswith(prefix + ":"):
                return True
    return False


def _optional_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    raise ValueError("Identificador numérico inválido en el token.")


def decode_and_validate_token(
    token: str,
    verification_key: str,
    algorithm: str = "RS256",
    issuer: str | None = None,
    audience: str | None = None,
) -> AuthClaims:
    """Decodifica y valida firma, vigencia y claims obligatorios del JWT."""
    options: dict[str, Any] = {
        "require": ["exp", "sub", "role"],
        "verify_exp": True,
        "verify_nbf": True,
        "verify_iat": True,
        "verify_iss": bool(issuer),
        "verify_aud": bool(audience),
    }
    decode_kwargs: dict[str, Any] = {
        "algorithms": [algorithm],
        "options": options,
        "leeway": 30,
    }
    if issuer:
        decode_kwargs["issuer"] = issuer
    if audience:
        decode_kwargs["audience"] = audience

    payload = jwt.decode(token, verification_key, **decode_kwargs)

    role = str(payload.get("role", "")).strip().lower()
    if role not in VALID_ROLES:
        raise InvalidTokenError("Rol de usuario inválido en el token.")

    sub = str(payload["sub"]).strip()
    if not sub:
        raise InvalidTokenError("Claim 'sub' vacío.")

    username = str(payload.get("username") or sub).strip()
    if not username:
        raise InvalidTokenError("Claim 'username' vacío.")

    try:
        cliente_id = _optional_int(payload.get("cliente_id"))
        sucursal_id = _optional_int(payload.get("sucursal_id"))
    except ValueError as exc:
        raise InvalidTokenError(str(exc)) from exc

    return AuthClaims(
        sub=sub,
        username=username,
        role=role,  # type: ignore[arg-type]
        cliente_id=cliente_id,
        sucursal_id=sucursal_id,
        iss=str(payload["iss"]) if payload.get("iss") is not None else None,
        jti=str(payload["jti"]) if payload.get("jti") is not None else None,
    )


async def _send_json_error(
    send: Send,
    status: int,
    message: str,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps({"error": message}, ensure_ascii=False).encode("utf-8")
    resp_headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if headers:
        resp_headers.extend(headers)
    await send({"type": "http.response.start", "status": status, "headers": resp_headers})
    await send({"type": "http.response.body", "body": body})


class JWTAuthMiddleware:
    """Middleware ASGI que protege los endpoints MCP sin afectar streams HTTP."""

    def __init__(
        self,
        app: ASGIApp,
        verification_key: str,
        algorithm: str = "RS256",
        allowed_origins: list[str] | None = None,
        issuer: str | None = None,
        audience: str | None = None,
        allowed_roles: frozenset[str] = ALLOWED_MEDICINA_ROLES,
        health_path: str = "/health",
    ) -> None:
        self.app = app
        self.verification_key = verification_key
        self.algorithm = algorithm
        self.allowed_origins = allowed_origins if allowed_origins is not None else ["http://localhost:*", "http://127.0.0.1:*"]
        self.issuer = issuer
        self.audience = audience
        self.allowed_roles = allowed_roles
        self.health_path = health_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path == self.health_path:
            payload = json.dumps({"status": "ok", "service": "medicina-mcp"}).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json; charset=utf-8"),
                        (b"content-length", str(len(payload)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": payload})
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}

        origin = headers.get("origin")
        if not is_origin_allowed(origin, self.allowed_origins):
            await _send_json_error(send, 403, f"Encabezado Origin no permitido: {origin}")
            return

        auth_header = headers.get("authorization", "")
        if not auth_header.lower().startswith("bearer "):
            await _send_json_error(
                send,
                401,
                "Falta encabezado Authorization Bearer válido.",
                headers=[(b"www-authenticate", b"Bearer")],
            )
            return

        token = auth_header[7:].strip()
        if not token:
            await _send_json_error(
                send,
                401,
                "Token Bearer vacío.",
                headers=[(b"www-authenticate", b"Bearer")],
            )
            return

        try:
            claims = decode_and_validate_token(
                token=token,
                verification_key=self.verification_key,
                algorithm=self.algorithm,
                issuer=self.issuer,
                audience=self.audience,
            )
        except InvalidTokenError as exc:
            await _send_json_error(
                send,
                401,
                f"Token JWT inválido o expirado: {exc}",
                headers=[(b"www-authenticate", b'Bearer error="invalid_token"')],
            )
            return

        if claims.role not in self.allowed_roles:
            await _send_json_error(
                send,
                403,
                f"El rol '{claims.role}' no tiene acceso al servidor MCP de Medicina.",
            )
            return

        ctx_token = _current_claims.set(claims)
        try:
            await self.app(scope, receive, send)
        finally:
            _current_claims.reset(ctx_token)
