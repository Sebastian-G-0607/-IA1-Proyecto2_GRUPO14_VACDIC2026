from __future__ import annotations

import os
import unicodedata
from typing import Any

import httpx
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from robotin.config.settings import (
    LOCAL_LLM_TIMEOUT_SECONDS,
    REMOTE_LLM_TIMEOUT_SECONDS,
    Settings,
    get_settings,
)


class LLMFactory:
    @staticmethod
    def list_ollama_models(base_url: str | None = None) -> list[str]:
        cfg = get_settings()
        target_url = (base_url or cfg.ollama_base_url).rstrip("/")
        try:
            response = httpx.get(f"{target_url}/api/tags", timeout=1.5)
            response.raise_for_status()
            payload = response.json()
            models = [
                str(entry.get("name", "")).strip()
                for entry in payload.get("models", [])
                if entry.get("name")
            ]
            return models
        except Exception:
            return []

    @classmethod
    def resolve_ollama_model(cls, requested_model: str | None = None, base_url: str | None = None) -> str:
        cfg = get_settings()
        desired = (requested_model or cfg.ollama_model).strip()
        installed = cls.list_ollama_models(base_url=base_url)
        if not installed:
            return desired
        if desired in installed:
            return desired
        for candidate in installed:
            if candidate.startswith(desired):
                return candidate
        return installed[0]

    @classmethod
    def create_ollama(
        cls,
        model: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        settings: Settings | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        cfg = settings or get_settings()
        resolved_base_url = (base_url or cfg.ollama_base_url).strip()
        resolved_model = cls.resolve_ollama_model(model or cfg.ollama_model, base_url=resolved_base_url)
        resolved_temp = cfg.llm_temperature if temperature is None else temperature
        resolved_timeout = LOCAL_LLM_TIMEOUT_SECONDS if timeout is None else timeout
        extra_kwargs: dict[str, Any] = dict(kwargs)
        client_kwargs = dict(extra_kwargs.pop("client_kwargs", None) or {})
        client_kwargs.setdefault("timeout", resolved_timeout)
        if resolved_model.startswith("qwen3") and "reasoning" not in extra_kwargs:
            extra_kwargs["reasoning"] = False
        return ChatOllama(
            model=resolved_model,
            base_url=resolved_base_url,
            temperature=resolved_temp,
            client_kwargs=client_kwargs,
            **extra_kwargs,
        )

    @classmethod
    def create_gemini(
        cls,
        model: str | None = None,
        api_key: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        settings: Settings | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        cfg = settings or get_settings()
        resolved_key = (api_key or cfg.gemini_api_key).strip()
        if not resolved_key:
            raise ValueError("Falta configurar GEMINI_API_KEY para utilizar el proveedor Gemini.")
        resolved_model = (model or cfg.gemini_model).strip()
        resolved_temp = cfg.llm_temperature if temperature is None else temperature
        resolved_timeout = REMOTE_LLM_TIMEOUT_SECONDS if timeout is None else timeout
        extra_kwargs: dict[str, Any] = dict(kwargs)
        extra_kwargs.setdefault("max_retries", 0)
        return ChatGoogleGenerativeAI(
            model=resolved_model,
            google_api_key=resolved_key,
            temperature=resolved_temp,
            timeout=resolved_timeout,
            **extra_kwargs,
        )

    @classmethod
    def create_openrouter(
        cls,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        settings: Settings | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        cfg = settings or get_settings()
        resolved_key = (api_key or cfg.openrouter_api_key).strip()
        if not resolved_key:
            raise ValueError("Falta configurar OPENROUTER_API_KEY para utilizar el proveedor OpenRouter.")
        resolved_model = (model or cfg.openrouter_model).strip()
        resolved_base_url = (base_url or cfg.openrouter_base_url).strip()
        resolved_temp = cfg.llm_temperature if temperature is None else temperature
        resolved_timeout = REMOTE_LLM_TIMEOUT_SECONDS if timeout is None else timeout
        extra_kwargs: dict[str, Any] = dict(kwargs)
        ascii_title = unicodedata.normalize("NFKD", cfg.app_name).encode("ascii", "ignore").decode("ascii")
        default_headers = {"X-Title": ascii_title or "Robotin"}
        default_headers.update(extra_kwargs.pop("default_headers", {}) or {})
        extra_kwargs.setdefault("max_retries", 0)
        return ChatOpenAI(
            model=resolved_model,
            api_key=resolved_key,
            base_url=resolved_base_url,
            temperature=resolved_temp,
            request_timeout=resolved_timeout,
            default_headers=default_headers,
            **extra_kwargs,
        )

    @classmethod
    def create_bedrock(
        cls,
        model: str | None = None,
        api_key: str | None = None,
        region_name: str | None = None,
        temperature: float | None = None,
        timeout: float | None = None,
        settings: Settings | None = None,
        **kwargs: Any,
    ) -> BaseChatModel:
        try:
            from langchain_aws import ChatBedrockConverse
        except ImportError as exc:
            raise ImportError(
                "Falta instalar langchain-aws para utilizar el proveedor Amazon Bedrock."
            ) from exc

        cfg = settings or get_settings()
        resolved_key = (api_key or cfg.bedrock_api_key).strip()
        if not resolved_key:
            raise ValueError(
                "Falta configurar AWS_BEARER_TOKEN_BEDROCK (o BEDROCK_API_KEY) para utilizar el proveedor Amazon Bedrock."
            )
        resolved_model = (model or cfg.bedrock_model).strip()
        if not resolved_model:
            raise ValueError("Falta configurar BEDROCK_MODEL para utilizar el proveedor Amazon Bedrock.")
        resolved_region = (region_name or cfg.bedrock_region).strip() or "us-east-1"
        resolved_temp = cfg.llm_temperature if temperature is None else temperature
        resolved_timeout = REMOTE_LLM_TIMEOUT_SECONDS if timeout is None else timeout
        extra_kwargs: dict[str, Any] = dict(kwargs)
        extra_kwargs.setdefault("max_retries", 0)

        os.environ["AWS_BEARER_TOKEN_BEDROCK"] = resolved_key

        return ChatBedrockConverse(
            model=resolved_model,
            region_name=resolved_region,
            temperature=resolved_temp,
            timeout=int(resolved_timeout),
            **extra_kwargs,
        )

    @classmethod
    def create(
        cls,
        provider: str | None = None,
        model: str | None = None,
        temperature: float | None = None,
        settings: Settings | None = None,
    ) -> tuple[BaseChatModel, str]:
        cfg = settings or get_settings()
        selected_provider = (provider or cfg.llm_provider).strip().lower()
        if selected_provider == "gemini":
            resolved_model = (model or cfg.gemini_model).strip()
            llm = cls.create_gemini(model=resolved_model, temperature=temperature, settings=cfg)
            return llm, f"Gemini ({resolved_model})"
        if selected_provider == "openrouter":
            resolved_model = (model or cfg.openrouter_model).strip()
            llm = cls.create_openrouter(model=resolved_model, temperature=temperature, settings=cfg)
            return llm, f"OpenRouter ({resolved_model})"
        if selected_provider == "bedrock":
            resolved_model = (model or cfg.bedrock_model).strip()
            llm = cls.create_bedrock(model=resolved_model, temperature=temperature, settings=cfg)
            return llm, f"Amazon Bedrock ({resolved_model})"
        resolved_model = cls.resolve_ollama_model(model or cfg.ollama_model, base_url=cfg.ollama_base_url)
        llm = cls.create_ollama(model=resolved_model, temperature=temperature, settings=cfg)
        return llm, f"Ollama ({resolved_model})"
