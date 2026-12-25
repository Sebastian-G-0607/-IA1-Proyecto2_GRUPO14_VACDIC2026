from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from robotin.config.settings import BASE_DIR, REPO_DIR, Settings, get_settings
from robotin.utils.logger import get_logger


class AuthBackendError(RuntimeError):
    """Error al comunicarse con la base de datos de autenticación."""


@dataclass(frozen=True)
class UserAccount:
    usuario_id: int
    usuario: str
    rol: str
    cliente_id: int | None
    sucursal_id: int | None
    nombre_mostrar: str = ""


@dataclass(frozen=True)
class AuthSession:
    user: UserAccount
    access_token: str
    claims: dict[str, Any]


class AuthService:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65536,
            parallelism=4,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )
        self._private_key_pem, self._public_key_pem = self._resolve_rsa_keys()
        if not self.settings.database_url and not self.settings.enable_dev_users:
            raise RuntimeError(
                "Falta configurar DATABASE_URL para autenticar usuarios en PostgreSQL "
                "(o habilita ROBOTIN_DEV_USERS=true solo en desarrollo)."
            )
        self._local_users: dict[str, tuple[UserAccount, str]] = {}
        if self.settings.enable_dev_users:
            self._seed_prototype_users()

    def _normalize_pem_or_load_path(self, raw_value: str, label: str) -> str:
        cleaned = raw_value.strip()
        if "-----BEGIN" in cleaned:
            pem = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\r\n", "\n").strip()
            if "-----END" not in pem:
                raise RuntimeError(
                    f"La clave {label} JWT parece estar incompleta (solo se leyó la primera línea). "
                    "En .env usa comillas dobles para valores multilínea, reemplaza saltos por \\n en una sola línea, "
                    "o indica la ruta al archivo .pem en JWT_PRIVATE_KEY / JWT_PUBLIC_KEY."
                )
            return pem

        candidate = Path(cleaned).expanduser()
        search_paths = [candidate] if candidate.is_absolute() else [candidate, BASE_DIR / candidate, REPO_DIR / candidate]
        for path in search_paths:
            if path.is_file():
                return path.read_text(encoding="utf-8").strip()
        raise RuntimeError(f"No se encontró la clave {label} JWT en: {candidate}")

    def _resolve_rsa_keys(self) -> tuple[str, str]:
        raw_priv = self.settings.jwt_private_key_env or self.settings.JWT_PRIVATE_KEY
        raw_pub = self.settings.jwt_public_key_env or self.settings.JWT_PUBLIC_KEY
        if raw_priv and raw_pub:
            return (
                self._normalize_pem_or_load_path(raw_priv, "privada"),
                self._normalize_pem_or_load_path(raw_pub, "pública"),
            )
        raise RuntimeError(
            "Faltan las claves JWT RS256. Configura JWT_PRIVATE_KEY y JWT_PUBLIC_KEY "
            "(o JWT_PRIVATE_KEY y JWT_PUBLIC_KEY) en el entorno."
        )

    def hash_password(self, plain_password: str) -> str:
        return self._hasher.hash(plain_password)

    def verify_password(self, plain_password: str, password_hash: str) -> bool:
        try:
            return self._hasher.verify(password_hash, plain_password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def _validate_role_constraints(
        self,
        rol: str,
        cliente_id: int | None,
        sucursal_id: int | None,
    ) -> None:
        if rol not in {"cliente", "farmaceutico", "gerente"}:
            raise ValueError(f"Rol no permitido: {rol}")
        if (rol == "cliente") != (cliente_id is not None):
            raise ValueError("Las cuentas de rol cliente requieren cliente_id y los demás roles no deben tenerlo.")
        if rol == "farmaceutico" and sucursal_id is None:
            raise ValueError("Las cuentas de rol farmaceutico requieren sucursal_id.")

    def register_local_user(
        self,
        usuario_id: int,
        usuario: str,
        plain_password: str,
        rol: str,
        cliente_id: int | None = None,
        sucursal_id: int | None = None,
        nombre_mostrar: str = "",
    ) -> UserAccount:
        normalized_role = rol.strip().lower()
        normalized_username = usuario.strip()
        self._validate_role_constraints(normalized_role, cliente_id, sucursal_id)
        account = UserAccount(
            usuario_id=usuario_id,
            usuario=normalized_username,
            rol=normalized_role,
            cliente_id=cliente_id,
            sucursal_id=sucursal_id,
            nombre_mostrar=nombre_mostrar or normalized_username,
        )
        self._local_users[normalized_username.lower()] = (account, self.hash_password(plain_password))
        return account

    def _seed_prototype_users(self) -> None:
        self.register_local_user(
            usuario_id=1,
            usuario="cliente",
            plain_password="cliente",
            rol="cliente",
            cliente_id=104,
            sucursal_id=None,
            nombre_mostrar="Ana Morales",
        )
        self.register_local_user(
            usuario_id=2,
            usuario="farmaceutico",
            plain_password="farmaceutico",
            rol="farmaceutico",
            cliente_id=None,
            sucursal_id=1,
            nombre_mostrar="Carlos Méndez",
        )
        self.register_local_user(
            usuario_id=3,
            usuario="gerente",
            plain_password="gerente",
            rol="gerente",
            cliente_id=None,
            sucursal_id=None,
            nombre_mostrar="Laura Castillo",
        )

    def _authenticate_from_postgres(self, username: str, password: str) -> UserAccount | None:
        if not self.settings.database_url:
            return None
        try:
            import psycopg

            with psycopg.connect(self.settings.database_url, connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        SELECT usuario_id, usuario, hash_contrasena, rol, cliente_id, sucursal_id
                        FROM farmacia.usuario_app
                        WHERE lower(usuario) = lower(%s)
                        LIMIT 1
                        """,
                        (username,),
                    )
                    row = cur.fetchone()
                    if not row:
                        return None
                    uid, db_user, stored_hash, rol, cliente_id, sucursal_id = row
                    if str(stored_hash).startswith("$argon2id$"):
                        if not self.verify_password(password, str(stored_hash)):
                            return None
                    else:
                        cur.execute("SELECT crypt(%s, %s) = %s", (password, stored_hash, stored_hash))
                        check_row = cur.fetchone()
                        if not check_row or not check_row[0]:
                            return None
                    return UserAccount(
                        usuario_id=int(uid),
                        usuario=str(db_user),
                        rol=str(rol).lower(),
                        cliente_id=int(cliente_id) if cliente_id is not None else None,
                        sucursal_id=int(sucursal_id) if sucursal_id is not None else None,
                        nombre_mostrar=str(db_user),
                    )
        except Exception as exc:
            get_logger().log(
                role="sistema",
                message="Error al autenticar contra PostgreSQL",
                error=str(exc),
            )
            raise AuthBackendError(f"No se pudo conectar o consultar PostgreSQL: {exc}") from exc

    def authenticate(self, username: str, password: str) -> AuthSession | None:
        cleaned_user = username.strip()
        if not cleaned_user or not password:
            return None

        db_account: UserAccount | None = None
        if self.settings.database_url:
            try:
                db_account = self._authenticate_from_postgres(cleaned_user, password)
            except AuthBackendError:
                if not self.settings.enable_dev_users:
                    raise

        if db_account is not None:
            token = self.issue_token(db_account)
            claims = self.verify_token(token)
            return AuthSession(user=db_account, access_token=token, claims=claims)

        if not self.settings.enable_dev_users:
            return None

        record = self._local_users.get(cleaned_user.lower())
        if record is None:
            return None
        account, password_hash = record
        if not self.verify_password(password, password_hash):
            return None
        token = self.issue_token(account)
        claims = self.verify_token(token)
        return AuthSession(user=account, access_token=token, claims=claims)

    def issue_token(self, user: UserAccount) -> str:
        now = datetime.now(timezone.utc)
        iat_ts = int(now.timestamp())
        exp_ts = int((now + timedelta(minutes=self.settings.jwt_exp_minutes)).timestamp())
        payload: dict[str, Any] = {
            "sub": str(user.usuario_id),
            "username": user.usuario,
            "role": user.rol,
            "cliente_id": user.cliente_id,
            "sucursal_id": user.sucursal_id,
            "iss": self.settings.jwt_issuer,
            "aud": self.settings.jwt_audience,
            "iat": iat_ts,
            "nbf": iat_ts,
            "exp": exp_ts,
            "jti": str(uuid.uuid4()),
        }
        headers = {
            "alg": "RS256",
            "typ": "JWT",
            "kid": self.settings.jwt_kid,
        }
        return jwt.encode(payload, self._private_key_pem, algorithm="RS256", headers=headers)

    def verify_token(self, token: str) -> dict[str, Any]:
        decode_kwargs: dict[str, Any] = {
            "algorithms": ["RS256"],
            "issuer": self.settings.jwt_issuer,
            "options": {
                "verify_aud": bool(self.settings.jwt_audience),
                "require": [
                    "sub",
                    "username",
                    "role",
                    "exp",
                    "iat",
                    "iss",
                    "jti",
                    "nbf",
                ],
            },
        }
        if self.settings.jwt_audience:
            decode_kwargs["audience"] = self.settings.jwt_audience
        return jwt.decode(token, self._public_key_pem, **decode_kwargs)

    def restore_session(self, token: str) -> AuthSession | None:
        if not token or not token.strip():
            return None
        try:
            claims = self.verify_token(token.strip())
            usuario_id = int(claims["sub"])
            usuario = str(claims["username"]).strip()
            rol = str(claims["role"]).strip().lower()
            cliente_id = int(claims["cliente_id"]) if claims.get("cliente_id") is not None else None
            sucursal_id = int(claims["sucursal_id"]) if claims.get("sucursal_id") is not None else None
            self._validate_role_constraints(rol, cliente_id, sucursal_id)
        except Exception:
            return None

        nombre_mostrar = usuario
        if self.settings.enable_dev_users:
            local_record = self._local_users.get(usuario.lower())
            if local_record is not None:
                nombre_mostrar = local_record[0].nombre_mostrar

        account = UserAccount(
            usuario_id=usuario_id,
            usuario=usuario,
            rol=rol,
            cliente_id=cliente_id,
            sucursal_id=sucursal_id,
            nombre_mostrar=nombre_mostrar,
        )
        return AuthSession(user=account, access_token=token.strip(), claims=claims)

    @property
    def public_key_pem(self) -> str:
        return self._public_key_pem


@lru_cache(maxsize=1)
def get_auth_service() -> AuthService:
    return AuthService()
