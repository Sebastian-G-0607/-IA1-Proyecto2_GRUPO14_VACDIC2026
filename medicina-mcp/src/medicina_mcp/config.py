"""Configuración tipada mediante variables de entorno para medicina-mcp."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def _resolve_default_prolog_main() -> Path:
    candidates = (
        _PACKAGE_ROOT / "prolog" / "main.pl",
        Path.cwd() / "prolog" / "main.pl",
        Path("/app/prolog/main.pl"),
    )
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


_DEFAULT_PROLOG_MAIN = _resolve_default_prolog_main()


def _load_pem(inline_pem: str | None, file_path: str | None) -> str | None:
    if inline_pem and inline_pem.strip():
        return inline_pem.replace("\\n", "\n").strip()
    if file_path and file_path.strip():
        path = Path(file_path.strip())
        if not path.exists():
            raise FileNotFoundError(f"No existe el archivo de llave PEM: {path}")
        return path.read_text(encoding="utf-8").strip()
    return None


class Settings(BaseSettings):
    """Parámetros de ejecución de medicina-mcp."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    host: str = Field(default="0.0.0.0", validation_alias="HOST")
    port: int = Field(default=8001, validation_alias="PORT")
    mcp_path: str = Field(default="/mcp", validation_alias="MCP_PATH")

    jwt_algorithm: Literal["RS256", "HS256"] = Field(default="RS256", validation_alias="JWT_ALGORITHM")
    jwt_public_key: str | None = Field(default=None, validation_alias="JWT_PUBLIC_KEY")
    jwt_public_key_path: str | None = Field(default=None, validation_alias="JWT_PUBLIC_KEY_PATH")
    jwt_private_key: str | None = Field(default=None, validation_alias="JWT_PRIVATE_KEY")
    jwt_private_key_path: str | None = Field(default=None, validation_alias="JWT_PRIVATE_KEY_PATH")
    jwt_secret: str | None = Field(default=None, validation_alias="JWT_SECRET")
    jwt_issuer: str | None = Field(default=None, validation_alias="JWT_ISSUER")
    jwt_audience: str | None = Field(default=None, validation_alias="JWT_AUDIENCE")

    service_jwt_private_key: str | None = Field(default=None, validation_alias="SERVICE_JWT_PRIVATE_KEY")
    service_jwt_private_key_path: str | None = Field(default=None, validation_alias="SERVICE_JWT_PRIVATE_KEY_PATH")
    service_jwt_kid: str = Field(default="robotin-mcp-medicina", validation_alias="SERVICE_JWT_KID")
    service_jwt_issuer: str | None = Field(default=None, validation_alias="SERVICE_JWT_ISSUER")
    service_jwt_audience: str = Field(default="", validation_alias="SERVICE_JWT_AUDIENCE")
    service_jwt_ttl_seconds: int = Field(default=300, validation_alias="SERVICE_JWT_TTL_SECONDS")

    allowed_origins: str = Field(
        default="http://localhost:*,http://127.0.0.1:*,http://[::1]:*",
        validation_alias="ALLOWED_ORIGINS",
    )

    db_mcp_url: str = Field(default="http://localhost:8004/mcp", validation_alias="DB_MCP_URL")
    db_mcp_service_token: str | None = Field(default=None, validation_alias="DB_MCP_SERVICE_TOKEN")
    db_mcp_timeout_seconds: float = Field(default=10.0, validation_alias="DB_MCP_TIMEOUT_SECONDS")

    db_view_inventario: str | None = Field(default=None, validation_alias="DB_VIEW_INVENTARIO")
    db_view_producto: str | None = Field(default=None, validation_alias="DB_VIEW_PRODUCTO")
    db_view_sucursal: str | None = Field(default=None, validation_alias="DB_VIEW_SUCURSAL")
    db_view_enfermedad: str | None = Field(default=None, validation_alias="DB_VIEW_ENFERMEDAD")

    prolog_main_path: Path = Field(default=_DEFAULT_PROLOG_MAIN, validation_alias="PROLOG_MAIN_PATH")

    @field_validator("jwt_issuer", "jwt_audience", "service_jwt_issuer", mode="before")
    @classmethod
    def _blank_to_none(cls, value: str | None) -> str | None:
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned or None
        return value

    @field_validator("service_jwt_kid", mode="before")
    @classmethod
    def _normalize_service_kid(cls, value: str | None) -> str:
        if isinstance(value, str) and value.strip():
            return value.strip()
        return "robotin-mcp-medicina"

    @field_validator("service_jwt_audience", mode="before")
    @classmethod
    def _normalize_service_audience(cls, value: str | None) -> str:
        if isinstance(value, str):
            return value.strip()
        return ""

    def resolve_public_key(self) -> str:
        """Obtiene la clave de verificación según el algoritmo configurado."""
        if self.jwt_algorithm == "RS256":
            key = _load_pem(self.jwt_public_key, self.jwt_public_key_path)
            if not key:
                raise ValueError("Se requiere JWT_PUBLIC_KEY o JWT_PUBLIC_KEY_PATH para RS256.")
            return key
        if not self.jwt_secret:
            raise ValueError("Se requiere JWT_SECRET cuando JWT_ALGORITHM=HS256.")
        return self.jwt_secret

    def resolve_private_key(self) -> str | None:
        """Obtiene la clave privada opcional para firmar tokens de servicio."""
        if self.jwt_algorithm == "RS256":
            service_key = _load_pem(self.service_jwt_private_key, self.service_jwt_private_key_path)
            if service_key:
                return service_key
            return _load_pem(self.jwt_private_key, self.jwt_private_key_path)
        return self.jwt_secret

    def resolve_service_issuer(self) -> str:
        """Resuelve el claim iss para tokens de servicio salientes."""
        if self.service_jwt_issuer and self.service_jwt_issuer.strip():
            return self.service_jwt_issuer.strip()
        if self.jwt_issuer and self.jwt_issuer.strip() and self.jwt_issuer.strip() != "robotin-mcp-client":
            return self.jwt_issuer.strip()
        return "robotin-mcp-medicina"

    def parsed_allowed_origins(self) -> list[str]:
        """Lista normalizada de orígenes permitidos."""
        return [item.strip() for item in self.allowed_origins.split(",") if item.strip()]
