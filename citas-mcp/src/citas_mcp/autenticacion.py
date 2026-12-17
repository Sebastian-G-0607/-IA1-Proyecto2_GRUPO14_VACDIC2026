"""Autenticación JWT RS256, validación de Origin y contexto de usuario por solicitud."""

from __future__ import annotations

import contextvars
from typing import Any
from uuid import UUID

import jwt
from jwt import InvalidTokenError

from citas_mcp.config import DEFAULT_JWT_ISSUER, normalizar_origen
from citas_mcp.modelos import (
    ROLES_VALIDOS,
    ErrorAutenticacion,
    ErrorAutorizacion,
    UsuarioAutenticado,
)

_usuario_actual_var: contextvars.ContextVar[UsuarioAutenticado | None] = contextvars.ContextVar(
    "usuario_autenticado",
    default=None,
)


def obtener_usuario_actual() -> UsuarioAutenticado:
    usuario = _usuario_actual_var.get()
    if usuario is None:
        raise ErrorAutenticacion("Se requiere un token JWT válido para ejecutar esta operación.")
    return usuario


def establecer_usuario_actual(
    usuario: UsuarioAutenticado,
) -> contextvars.Token[UsuarioAutenticado | None]:
    return _usuario_actual_var.set(usuario)


def restablecer_usuario_actual(token: contextvars.Token[UsuarioAutenticado | None]) -> None:
    _usuario_actual_var.reset(token)


def exigir_rol(usuario: UsuarioAutenticado, roles_permitidos: set[str] | frozenset[str]) -> None:
    if usuario.rol not in roles_permitidos:
        raise ErrorAutorizacion(
            f"El rol '{usuario.rol}' no tiene permisos para realizar esta operación."
        )


def _validar_entero_positivo_estricto(valor: Any, nombre_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErrorAutenticacion(
            f"El campo '{nombre_campo}' del token debe ser un entero positivo."
        )
    if valor <= 0:
        raise ErrorAutenticacion(
            f"El campo '{nombre_campo}' del token debe ser mayor que cero."
        )
    return valor


def _validar_uuid_v4(valor: Any, nombre_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ErrorAutenticacion(f"El campo '{nombre_campo}' del token debe ser un UUID v4 válido.")
    limpio = valor.strip()
    try:
        parsed = UUID(limpio)
    except ValueError as exc:
        raise ErrorAutenticacion(
            f"El campo '{nombre_campo}' del token no tiene formato UUID válido."
        ) from exc
    if parsed.version != 4 or str(parsed) != limpio.lower():
        raise ErrorAutenticacion(f"El campo '{nombre_campo}' del token debe ser un UUID v4 válido.")
    return str(parsed)


def _validar_timestamp_unix(valor: Any, nombre_campo: str) -> None:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ErrorAutenticacion(
            f"El campo '{nombre_campo}' del token debe ser un timestamp Unix numérico."
        )


class ValidadorJWT:
    """Valida tokens JWT RS256 emitidos por el cliente Robotín usando solo la clave pública."""

    def __init__(
        self,
        public_key_pem: str,
        issuer: str = DEFAULT_JWT_ISSUER,
        audience: str | None = None,
        leeway_seconds: int = 0,
    ) -> None:
        if not public_key_pem or not public_key_pem.strip():
            raise ValueError("La clave pública JWT es obligatoria.")
        if not issuer or not issuer.strip():
            raise ValueError("El emisor (JWT_ISSUER) es obligatorio.")
        self._public_key_pem = public_key_pem
        self._issuer = issuer.strip()
        self._audience = audience.strip() if audience and audience.strip() else None
        self._leeway_seconds = leeway_seconds

    def validar_encabezado_authorization(self, authorization: str | None) -> UsuarioAutenticado:
        if not authorization:
            raise ErrorAutenticacion("Falta el encabezado Authorization.")

        partes = authorization.strip().split(" ", 1)
        if len(partes) != 2 or partes[0].lower() != "bearer" or not partes[1].strip():
            raise ErrorAutenticacion(
                "El encabezado Authorization debe usar el formato 'Bearer <token>'."
            )

        return self.validar_token(partes[1].strip())

    def validar_token(self, token: str) -> UsuarioAutenticado:
        try:
            header = jwt.get_unverified_header(token)
        except InvalidTokenError as exc:
            raise ErrorAutenticacion("Token JWT malformado.") from exc

        if header.get("alg") != "RS256":
            raise ErrorAutenticacion("Algoritmo JWT no permitido; se requiere RS256.")
        if header.get("typ") != "JWT":
            raise ErrorAutenticacion("El encabezado del token debe especificar typ='JWT'.")

        opciones: dict[str, Any] = {
            "require": ["sub", "exp", "iat", "iss", "jti", "nbf"],
            "verify_signature": True,
            "verify_exp": True,
            "verify_iat": True,
            "verify_nbf": True,
            "verify_iss": True,
            "verify_aud": self._audience is not None,
        }

        kwargs: dict[str, Any] = {
            "algorithms": ["RS256"],
            "issuer": self._issuer,
            "options": opciones,
            "leeway": self._leeway_seconds,
        }
        if self._audience is not None:
            kwargs["audience"] = self._audience

        try:
            payload = jwt.decode(token, self._public_key_pem, **kwargs)
        except jwt.ExpiredSignatureError as exc:
            raise ErrorAutenticacion("El token JWT ha expirado.") from exc
        except jwt.ImmatureSignatureError as exc:
            raise ErrorAutenticacion("El token JWT aún no es válido (nbf futuro).") from exc
        except jwt.InvalidIssuerError as exc:
            raise ErrorAutenticacion("El emisor (iss) del token JWT no es válido.") from exc
        except InvalidTokenError as exc:
            raise ErrorAutenticacion("Token JWT inválido.") from exc

        return self._extraer_usuario(payload)

    @staticmethod
    def _extraer_usuario(payload: dict[str, Any]) -> UsuarioAutenticado:
        sub = payload.get("sub")
        if not isinstance(sub, str) or not sub.strip():
            raise ErrorAutenticacion("El token JWT no contiene un 'sub' válido.")

        username = payload.get("username")
        if not isinstance(username, str) or not username.strip():
            raise ErrorAutenticacion("El token JWT no contiene un 'username' válido.")

        jti = _validar_uuid_v4(payload.get("jti"), "jti")
        _validar_timestamp_unix(payload.get("exp"), "exp")
        _validar_timestamp_unix(payload.get("iat"), "iat")
        _validar_timestamp_unix(payload.get("nbf"), "nbf")

        role_raw = payload.get("role")
        if not isinstance(role_raw, str) or not role_raw.strip():
            raise ErrorAutenticacion("El token JWT no contiene un campo 'role' válido.")

        rol = role_raw.strip().lower()
        if rol not in ROLES_VALIDOS:
            raise ErrorAutenticacion("El rol indicado en el token JWT no está autorizado.")

        if "cliente_id" not in payload or "sucursal_id" not in payload:
            raise ErrorAutenticacion(
                "El token JWT debe incluir los campos 'cliente_id' y 'sucursal_id'."
            )

        raw_cliente_id = payload["cliente_id"]
        raw_sucursal_id = payload["sucursal_id"]

        cliente_id: int | None = (
            None
            if raw_cliente_id is None
            else _validar_entero_positivo_estricto(raw_cliente_id, "cliente_id")
        )
        sucursal_id: int | None = (
            None
            if raw_sucursal_id is None
            else _validar_entero_positivo_estricto(raw_sucursal_id, "sucursal_id")
        )

        # Nunca se sustituyen cliente_id ni sucursal_id usando sub o username.
        if rol == "cliente" and cliente_id is None:
            raise ErrorAutenticacion("El token de cliente requiere un 'cliente_id' entero válido.")
        if rol == "farmaceutico" and sucursal_id is None:
            raise ErrorAutenticacion(
                "El token de farmacéutico requiere un 'sucursal_id' entero válido."
            )

        return UsuarioAutenticado(
            sub=sub.strip(),
            rol=rol,  # type: ignore[arg-type]
            cliente_id=cliente_id,
            sucursal_id=sucursal_id,
            username=username.strip(),
            jti=jti,
        )


def validar_origin(origin: str | None, allowed_origins: tuple[str, ...]) -> bool:
    """Valida el encabezado Origin si está presente (protección contra DNS rebinding / CSRF)."""
    if origin is None or not origin.strip():
        return True
    return normalizar_origen(origin) in allowed_origins
