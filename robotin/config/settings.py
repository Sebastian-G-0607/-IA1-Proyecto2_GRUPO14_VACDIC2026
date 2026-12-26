from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BASE_DIR.parent

load_dotenv(REPO_DIR / ".env", override=False)
load_dotenv(BASE_DIR / ".env", override=False)

CARD_METADATA: dict[str, dict[str, str]] = {
    "medicina": {
        "label": "Medicina",
        "description": "Orientación clínica, interacciones y existencias por principio activo",
        "env_var": "MCP_MEDICINA_URL",
        "default_url": "http://localhost:8001/mcp",
    },
    "soporte": {
        "label": "Soporte al cliente",
        "description": "Catálogo comercial, precios vigentes, políticas y búsqueda asistida",
        "env_var": "MCP_SOPORTE_URL",
        "default_url": "http://localhost:8002/mcp",
    },
    "marketing": {
        "label": "Marketing",
        "description": "Segmentación de clientes, riesgo de abandono y campañas",
        "env_var": "MCP_MARKETING_URL",
        "default_url": "http://localhost:8003/mcp",
    },
    "base_de_datos": {
        "label": "Base de datos",
        "description": "Consultas comerciales, inventario consolidado y reportes operativos",
        "env_var": "MCP_BASE_DE_DATOS_URL",
        "default_url": "http://localhost:8004/mcp",
    },
    "citas": {
        "label": "Citas",
        "description": "Servicios clínicos en sucursal, disponibilidad y gestión de agenda",
        "env_var": "MCP_CITAS_URL",
        "default_url": "http://localhost:8005/mcp",
    },
}

ROLE_LABELS: dict[str, str] = {
    "cliente": "Cliente",
    "farmaceutico": "Farmacéutico",
    "gerente": "Gerente",
}

LOCAL_LLM_TIMEOUT_SECONDS: float = 130.0
REMOTE_LLM_TIMEOUT_SECONDS: float = 60.0


@dataclass(frozen=True)
class MCPServerEndpoint:
    key: str
    label: str
    description: str
    url: str


@dataclass
class Settings:
    app_name: str = "Robotín"
    app_purpose: str = (
        "Orientación farmacéutica, consulta de medicamentos, agenda de consultorio y gestión de sucursales."
    )
    llm_provider: str = ""
    ollama_base_url: str = field(
        default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").strip()
    )
    ollama_model: str = ""
    openrouter_api_key: str = field(default_factory=lambda: os.getenv("OPENROUTER_API_KEY", "").strip())
    openrouter_model: str = ""
    openrouter_base_url: str = field(
        default_factory=lambda: os.getenv("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1").strip()
    )
    bedrock_api_key: str = field(
        default_factory=lambda: os.getenv(
            "AWS_BEARER_TOKEN_BEDROCK", os.getenv("BEDROCK_API_KEY", "")
        ).strip()
    )
    bedrock_model: str = ""
    bedrock_region: str = field(
        default_factory=lambda: os.getenv(
            "BEDROCK_REGION", os.getenv("AWS_REGION", os.getenv("AWS_DEFAULT_REGION", "us-east-1"))
        ).strip()
    )
    llm_temperature: float | None = None
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", "").strip())
    enable_dev_users: bool = field(
        default_factory=lambda: os.getenv("ROBOTIN_DEV_USERS", "false").strip().lower()
        in {"1", "true", "yes", "on"}
    )
    jwt_issuer: str = field(
        default_factory=lambda: os.getenv("JWT_ISSUER", "").strip() or "robotin-mcp-client"
    )
    jwt_kid: str = field(
        default_factory=lambda: os.getenv("JWT_KID", "").strip() or "robotin-mcp-client"
    )
    jwt_audience: str = field(default_factory=lambda: os.getenv("JWT_AUDIENCE", "").strip())
    jwt_exp_minutes: int = field(default_factory=lambda: int(os.getenv("JWT_EXP_MINUTES", "60")))
    JWT_PRIVATE_KEY: str = field(default_factory=lambda: os.getenv("JWT_PRIVATE_KEY", "").strip())
    JWT_PUBLIC_KEY: str = field(default_factory=lambda: os.getenv("JWT_PUBLIC_KEY", "").strip())
    jwt_private_key_env: str = field(default_factory=lambda: os.getenv("JWT_PRIVATE_KEY", "").strip())
    jwt_public_key_env: str = field(default_factory=lambda: os.getenv("JWT_PUBLIC_KEY", "").strip())
    roles_data: dict[str, Any] = field(default_factory=dict)
    llm_models_data: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.roles_data:
            roles_path = BASE_DIR / "config" / "roles.yaml"
            with roles_path.open("r", encoding="utf-8") as handle:
                self.roles_data = yaml.safe_load(handle) or {}
        if not self.llm_models_data:
            models_path = BASE_DIR / "config" / "llm_models.yaml"
            with models_path.open("r", encoding="utf-8") as handle:
                self.llm_models_data = yaml.safe_load(handle) or {}
        if not self.llm_provider:
            self.llm_provider = str(self.llm_models_data.get("default_provider", "ollama")).strip().lower()
        else:
            self.llm_provider = self.llm_provider.strip().lower()
        if not self.ollama_model:
            self.ollama_model = self.get_default_model("ollama")
        if not self.openrouter_model:
            self.openrouter_model = self.get_default_model("openrouter")
        if not self.bedrock_model:
            self.bedrock_model = self.get_default_model("bedrock")
        if self.llm_temperature is None:
            raw_temp = self.llm_models_data.get("temperature", 0.2)
            self.llm_temperature = float(raw_temp)

    def get_llm_providers(self) -> dict[str, dict[str, Any]]:
        providers = self.llm_models_data.get("providers", {})
        return providers if isinstance(providers, dict) else {}

    def get_provider_labels(self) -> dict[str, str]:
        return {
            str(key).strip().lower(): str((cfg or {}).get("label") or key).strip()
            for key, cfg in self.get_llm_providers().items()
            if key
        }

    def get_provider_models(self, provider: str) -> list[str]:
        provider_cfg = self.get_llm_providers().get(provider.strip().lower(), {}) or {}
        raw_models = provider_cfg.get("models", []) or []
        models = [str(m).strip() for m in raw_models if str(m).strip()]
        default_model = str(provider_cfg.get("default_model", "")).strip()
        if default_model and default_model not in models:
            models.insert(0, default_model)
        return models

    def get_default_model(self, provider: str | None = None) -> str:
        selected = (provider or self.llm_provider).strip().lower()
        provider_cfg = self.get_llm_providers().get(selected, {}) or {}
        default_model = str(provider_cfg.get("default_model", "")).strip()
        if default_model:
            return default_model
        models = self.get_provider_models(selected)
        return models[0] if models else ""

    def get_mcp_endpoints(self) -> dict[str, MCPServerEndpoint]:
        endpoints: dict[str, MCPServerEndpoint] = {}
        for key, meta in CARD_METADATA.items():
            url = os.getenv(meta["env_var"], meta["default_url"]).strip()
            endpoints[key] = MCPServerEndpoint(
                key=key,
                label=meta["label"],
                description=meta["description"],
                url=url,
            )
        return endpoints

    def get_role_config(self, role: str) -> dict[str, Any]:
        roles = self.roles_data.get("roles", {})
        return roles.get(role.lower(), {})

    def get_allowed_cards(self, role: str) -> dict[str, dict[str, list[str]]]:
        role_cfg = self.get_role_config(role)
        return role_cfg.get("tarjetas", {})

    def get_confirmation_tools(self) -> set[str]:
        items = self.roles_data.get("requiere_confirmacion", [])
        return {str(item).strip() for item in items if item}

    def requires_confirmation(self, card_key: str, tool_name: str) -> bool:
        qualified = f"{card_key}.{tool_name}"
        confirmation_set = self.get_confirmation_tools()
        return qualified in confirmation_set or tool_name in confirmation_set

    def get_llm_timeout(self, provider: str | None = None) -> float:
        selected = (provider or self.llm_provider).strip().lower()
        if selected == "ollama":
            return LOCAL_LLM_TIMEOUT_SECONDS
        return REMOTE_LLM_TIMEOUT_SECONDS


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
