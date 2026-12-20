"""Pruebas de autenticación JWT RS256 según el contrato del equipo y validación de Origin."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid1, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from citas_mcp.autenticacion import ValidadorJWT, validar_origin
from citas_mcp.config import cargar_configuracion
from citas_mcp.modelos import ErrorAutenticacion


def test_jwt_valido_cliente(validador_jwt: ValidadorJWT, emitir_jwt) -> None:
    jti_esperado = str(uuid4())
    token = emitir_jwt(
        role="cliente",
        sub="cli-101",
        username="maria.lopez",
        cliente_id=101,
        sucursal_id=None,
        jti=jti_esperado,
    )
    usuario = validador_jwt.validar_encabezado_authorization(f"Bearer {token}")
    assert usuario.sub == "cli-101"
    assert usuario.username == "maria.lopez"
    assert usuario.rol == "cliente"
    assert usuario.cliente_id == 101
    assert usuario.sucursal_id is None
    assert usuario.jti == jti_esperado


def test_jwt_valido_farmaceutico_y_gerente(validador_jwt: ValidadorJWT, emitir_jwt) -> None:
    tok_farm = emitir_jwt(
        role="farmaceutico",
        sub="farm-1",
        username="carlos.farm",
        cliente_id=None,
        sucursal_id=2,
    )
    farm = validador_jwt.validar_token(tok_farm)
    assert farm.rol == "farmaceutico"
    assert farm.username == "carlos.farm"
    assert farm.sucursal_id == 2
    assert farm.cliente_id is None

    tok_ger = emitir_jwt(
        role="gerente",
        sub="ger-1",
        username="ana.gerente",
        cliente_id=None,
        sucursal_id=None,
    )
    ger = validador_jwt.validar_token(tok_ger)
    assert ger.rol == "gerente"
    assert ger.username == "ana.gerente"
    assert ger.cliente_id is None
    assert ger.sucursal_id is None


def test_rechaza_authorization_ausente_o_malformado(validador_jwt: ValidadorJWT) -> None:
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_encabezado_authorization(None)
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_encabezado_authorization("Basic abc123")
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_encabezado_authorization("Bearer ")


def test_rechaza_jwt_alterado_y_firma_invalida(validador_jwt: ValidadorJWT, emitir_jwt) -> None:
    token = emitir_jwt(role="cliente", cliente_id=101)
    partes = token.split(".")
    # Payload alterado
    alterado_payload = f"{partes[0]}.{partes[1][:-2]}aa.{partes[2]}"
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(alterado_payload)

    # Firma alterada
    ultimo = "A" if partes[2][-1] != "A" else "B"
    alterado_firma = f"{partes[0]}.{partes[1]}.{partes[2][:-1]}{ultimo}"
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(alterado_firma)


def test_rechaza_jwt_firmado_con_otra_clave_rsa(validador_jwt: ValidadorJWT) -> None:
    otra_clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    otra_priv = otra_clave.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    ahora = datetime.now(timezone.utc)
    iat_ts = int(ahora.timestamp())
    token = jwt.encode(
        {
            "sub": "cli-101",
            "username": "maria.lopez",
            "role": "cliente",
            "cliente_id": 101,
            "sucursal_id": None,
            "iss": "robotin-mcp-client",
            "jti": str(uuid4()),
            "iat": iat_ts,
            "nbf": iat_ts,
            "exp": int((ahora + timedelta(minutes=10)).timestamp()),
        },
        otra_priv,
        algorithm="RS256",
        headers={"alg": "RS256", "typ": "JWT"},
    )
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(token)


def test_rechaza_jwt_expirado_y_nbf_futuro(validador_jwt: ValidadorJWT, emitir_jwt) -> None:
    tok_expirado = emitir_jwt(role="cliente", cliente_id=101, exp_delta_segundos=-30)
    with pytest.raises(ErrorAutenticacion, match="expirado"):
        validador_jwt.validar_token(tok_expirado)

    tok_nbf_futuro = emitir_jwt(role="cliente", cliente_id=101, nbf_delta_segundos=120)
    with pytest.raises(ErrorAutenticacion, match="nbf"):
        validador_jwt.validar_token(tok_nbf_futuro)


def test_rechaza_algoritmo_no_rs256_y_typ_invalido(
    validador_jwt: ValidadorJWT, emitir_jwt, par_claves_rsa
) -> None:
    _, pub_pem = par_claves_rsa
    ahora = datetime.now(timezone.utc)
    iat_ts = int(ahora.timestamp())
    token_hs256 = jwt.encode(
        {
            "sub": "cli-101",
            "username": "maria.lopez",
            "role": "cliente",
            "cliente_id": 101,
            "sucursal_id": None,
            "iss": "robotin-mcp-client",
            "jti": str(uuid4()),
            "iat": iat_ts,
            "nbf": iat_ts,
            "exp": int((ahora + timedelta(minutes=10)).timestamp()),
        },
        "secreto-simetrico-de-prueba-32-bytes!",
        algorithm="HS256",
    )
    with pytest.raises(ErrorAutenticacion, match="RS256"):
        validador_jwt.validar_token(token_hs256)

    token_none = jwt.encode(
        {"sub": "cli-101", "username": "maria", "role": "cliente", "cliente_id": 101},
        "",
        algorithm="none",
    )
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(token_none)

    tok_typ_malo = emitir_jwt(
        role="cliente", cliente_id=101, headers_extra={"typ": "at+jwt"}
    )
    with pytest.raises(ErrorAutenticacion, match="typ"):
        validador_jwt.validar_token(tok_typ_malo)

    assert pub_pem.startswith("-----BEGIN PUBLIC KEY-----")


def test_rechaza_issuer_incorrecto_y_role_invalido(
    validador_jwt: ValidadorJWT, emitir_jwt
) -> None:
    # Issuer incorrecto
    with pytest.raises(ErrorAutenticacion, match="emisor"):
        validador_jwt.validar_token(emitir_jwt(role="gerente", issuer="otro-emisor"))

    # Role no permitido
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(emitir_jwt(role="admin"))
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(emitir_jwt(role=""))

    # Claim legacy 'rol' sin 'role' debe rechazarse
    tok_solo_rol = emitir_jwt(
        role="gerente",
        omitir_campos={"role"},
        claims_extra={"rol": "gerente"},
    )
    with pytest.raises(ErrorAutenticacion, match="role"):
        validador_jwt.validar_token(tok_solo_rol)


@pytest.mark.parametrize(
    "campo_faltante",
    ["sub", "username", "role", "cliente_id", "sucursal_id", "exp", "iat", "iss", "jti", "nbf"],
)
def test_rechaza_claims_obligatorios_faltantes(
    validador_jwt: ValidadorJWT, emitir_jwt, campo_faltante: str
) -> None:
    token = emitir_jwt(role="cliente", cliente_id=101, omitir_campos={campo_faltante})
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(token)


def test_rechaza_identificadores_invalidos_y_no_usa_sub_ni_username(
    validador_jwt: ValidadorJWT, emitir_jwt
) -> None:
    # Cliente con cliente_id=None aunque sub y username parezcan numéricos -> prohibido sustituir
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(
            emitir_jwt(role="cliente", sub="101", username="101", cliente_id=None)
        )

    # Cliente con cliente_id de tipo incorrecto o no positivo
    for valor_invalido in ("101", "abc", 0, -5, True, 1.5):
        with pytest.raises(ErrorAutenticacion):
            validador_jwt.validar_token(emitir_jwt(role="cliente", cliente_id=valor_invalido))

    # Farmacéutico con sucursal_id=None aunque sub y username sean numéricos -> prohibido sustituir
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(
            emitir_jwt(role="farmaceutico", sub="1", username="1", sucursal_id=None)
        )

    # Farmacéutico con sucursal_id inválido
    for valor_invalido in ("1", "suc-1", 0, -2, False):
        with pytest.raises(ErrorAutenticacion):
            validador_jwt.validar_token(
                emitir_jwt(role="farmaceutico", sucursal_id=valor_invalido)
            )

    # Gerente con cliente_id o sucursal_id no nulo pero inválido
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(emitir_jwt(role="gerente", cliente_id="invalido"))
    with pytest.raises(ErrorAutenticacion):
        validador_jwt.validar_token(emitir_jwt(role="gerente", sucursal_id=0))

    # jti que no es UUID v4 (UUID v1 o texto arbitrario)
    with pytest.raises(ErrorAutenticacion, match="UUID v4"):
        validador_jwt.validar_token(emitir_jwt(role="gerente", jti=str(uuid1())))
    with pytest.raises(ErrorAutenticacion, match="UUID"):
        validador_jwt.validar_token(emitir_jwt(role="gerente", jti="no-es-uuid"))


def test_configuracion_defecto_jwt_issuer_y_sin_audience(
    monkeypatch: pytest.MonkeyPatch, par_claves_rsa
) -> None:
    _, pub_pem = par_claves_rsa
    monkeypatch.setenv("CITAS_APP_USER", "robotin_citas")
    monkeypatch.setenv("CITAS_APP_PASSWORD", "contrasena_prueba_unitaria")
    monkeypatch.delenv("JWT_PUBLIC_KEY_PATH", raising=False)
    monkeypatch.setenv("JWT_PUBLIC_KEY_PEM", pub_pem)
    monkeypatch.delenv("JWT_ISSUER", raising=False)
    monkeypatch.delenv("JWT_AUDIENCE", raising=False)

    cfg = cargar_configuracion()
    assert cfg.pg_db == "citas"
    assert cfg.jwt_issuer == "robotin-mcp-client"
    assert cfg.jwt_audience is None
    assert cfg.mcp_json_response is True


def test_validacion_encabezado_origin() -> None:
    permitidos = ("http://localhost:6274", "http://localhost:8501")
    assert validar_origin(None, permitidos) is True
    assert validar_origin("", permitidos) is True
    assert validar_origin("http://localhost:6274", permitidos) is True
    assert validar_origin("http://LOCALHOST:6274/", permitidos) is True
    assert validar_origin("https://sitio-malicioso.example", permitidos) is False
