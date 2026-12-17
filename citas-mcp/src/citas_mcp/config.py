"""Carga y validación de configuración desde variables de entorno y archivos externos."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from citas_mcp.modelos import ZONA_HORARIA_NOMBRE

DEFAULT_ALLOWED_ORIGINS = (
    "http://localhost:6274",
    "http://127.0.0.1:6274",
    "http://localhost:8501",
    "http://127.0.0.1:8501",
)
DEFAULT_HORAS_MINIMAS_CANCELACION = 2
DEFAULT_JWT_ISSUER = "robotin-mcp-client"


@dataclass(frozen=True, slots=True)
class ConfiguracionServidor:
    mcp_host: str
    mcp_port: int
    mcp_json_response: bool
    allowed_origins: tuple[str, ...]
    pg_host: str
    pg_port: int
    pg_db: str
    pg_user: str
    pg_password: str
    jwt_public_key_pem: str
    jwt_issuer: str
    jwt_audience: str | None
    jwt_leeway_seconds: int
    google_credentials_path: str | None
    google_credentials_json: str | None
    calendarios_por_sucursal: dict[int, str]
    horas_minimas_cancelacion: int
    timezone: str = ZONA_HORARIA_NOMBRE

    @property
    def postgres_dsn(self) -> str:
        return (
            f"host={self.pg_host} "
            f"port={self.pg_port} "
            f"dbname={self.pg_db} "
            f"user={self.pg_user} "
            f"password={self.pg_password} "
            f"options='-c timezone={self.timezone}'"
        )


def normalizar_origen(origen: str) -> str:
    return origen.strip().rstrip("/").lower()


def _validar_pem_rsa_publica(pem: str) -> str:
    try:
        clave = load_pem_public_key(pem.encode("utf-8"))
    except Exception as exc:
        raise ValueError("La clave pública JWT no tiene un formato PEM válido.") from exc
    if not isinstance(clave, RSAPublicKey):
        raise ValueError("La clave pública JWT debe ser una clave pública RSA compatible con RS256.")
    return pem


def _cargar_clave_publica_jwt() -> str:
    ruta = os.getenv("JWT_PUBLIC_KEY_PATH", "").strip()
    if ruta:
        contenido = Path(ruta).read_text(encoding="utf-8").strip()
        if contenido:
            return _validar_pem_rsa_publica(contenido)
    inline = os.getenv("JWT_PUBLIC_KEY_PEM", "").strip()
    if inline:
        return _validar_pem_rsa_publica(inline.replace("\\n", "\n"))
    raise ValueError(
        "Debe configurar JWT_PUBLIC_KEY_PATH o JWT_PUBLIC_KEY_PEM con la clave pública RSA (PEM)."
    )


def _parsear_booleano_env(nombre: str, defecto: bool) -> bool:
    raw = os.getenv(nombre, "").strip().lower()
    if not raw:
        return defecto
    if raw in ("1", "true", "yes", "si", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"La variable {nombre} debe ser booleana (true o false).")


def _cargar_calendarios_por_sucursal() -> dict[int, str]:
    raw_json = ""
    ruta = os.getenv("GOOGLE_CALENDAR_SUCURSALES_PATH", "").strip()
    if ruta:
        raw_json = Path(ruta).read_text(encoding="utf-8").strip()
    else:
        raw_json = os.getenv("GOOGLE_CALENDAR_SUCURSALES_JSON", "").strip()

    if not raw_json:
        return {}

    try:
        datos = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("GOOGLE_CALENDAR_SUCURSALES_JSON no contiene un JSON válido.") from exc

    if not isinstance(datos, dict):
        raise ValueError(
            "La configuración de calendarios por sucursal debe ser un objeto JSON {sucursal_id: calendar_id}."
        )

    mapa: dict[int, str] = {}
    for clave, valor in datos.items():
        try:
            sucursal_id = int(str(clave).strip())
        except ValueError as exc:
            raise ValueError(f"Identificador de sucursal inválido en calendarios: {clave!r}") from exc
        if sucursal_id <= 0:
            raise ValueError(f"El identificador de sucursal debe ser positivo: {sucursal_id}")
        if not isinstance(valor, str) or not valor.strip():
            raise ValueError(f"Calendar ID inválido para sucursal {sucursal_id}")
        mapa[sucursal_id] = valor.strip()
    return mapa


def _parsear_origenes_permitidos() -> tuple[str, ...]:
    raw = os.getenv("MCP_ALLOWED_ORIGINS", "").strip()
    if not raw:
        return tuple(normalizar_origen(o) for o in DEFAULT_ALLOWED_ORIGINS)
    origenes = [normalizar_origen(item) for item in raw.split(",") if item.strip()]
    if "*" in origenes:
        raise ValueError("No se permite '*' en MCP_ALLOWED_ORIGINS; declare los orígenes explícitamente.")
    return tuple(origenes)


def cargar_configuracion() -> ConfiguracionServidor:
    pg_user = os.getenv("CITAS_APP_USER", "robotin_citas").strip()
    if pg_user != "robotin_citas":
        raise ValueError("El servidor MCP debe conectarse exclusivamente con el usuario 'robotin_citas'.")

    pg_password = os.getenv("CITAS_APP_PASSWORD", "").strip()
    if not pg_password:
        raise ValueError("La variable de entorno CITAS_APP_PASSWORD es obligatorio configurarla.")

    mcp_port = int(os.getenv("MCP_PORT", "8005"))
    pg_port = int(os.getenv("CITAS_PG_PORT", "5432"))
    horas_minimas = int(
        os.getenv("POLITICA_CANCELACION_HORAS_MINIMAS", str(DEFAULT_HORAS_MINIMAS_CANCELACION))
    )
    if horas_minimas < 0:
        raise ValueError("POLITICA_CANCELACION_HORAS_MINIMAS no puede ser negativo.")

    leeway = int(os.getenv("JWT_LEEWAY_SECONDS", "0"))
    if leeway < 0:
        raise ValueError("JWT_LEEWAY_SECONDS no puede ser negativo.")

    jwt_issuer = os.getenv("JWT_ISSUER", DEFAULT_JWT_ISSUER).strip()
    if not jwt_issuer:
        raise ValueError("La variable de entorno JWT_ISSUER no puede estar vacía.")
    jwt_audience = os.getenv("JWT_AUDIENCE", "").strip() or None

    return ConfiguracionServidor(
        mcp_host=os.getenv("MCP_HOST", "0.0.0.0").strip(),
        mcp_port=mcp_port,
        mcp_json_response=_parsear_booleano_env("MCP_JSON_RESPONSE", True),
        allowed_origins=_parsear_origenes_permitidos(),
        pg_host=os.getenv("CITAS_PG_HOST", "citas-db").strip(),
        pg_port=pg_port,
        pg_db=os.getenv("POSTGRES_DB", "robotin_citas_db").strip(),
        pg_user=pg_user,
        pg_password=pg_password,
        jwt_public_key_pem=_cargar_clave_publica_jwt(),
        jwt_issuer=jwt_issuer,
        jwt_audience=jwt_audience,
        jwt_leeway_seconds=leeway,
        google_credentials_path=os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", "").strip() or None,
        google_credentials_json=os.getenv("GOOGLE_CALENDAR_CREDENTIALS_JSON", "").strip() or None,
        calendarios_por_sucursal=_cargar_calendarios_por_sucursal(),
        horas_minimas_cancelacion=horas_minimas,
    )
