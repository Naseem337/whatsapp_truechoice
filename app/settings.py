"""Process-wide settings (from env / .env) and secret resolution.

Client-specific settings live in clients/<id>/client.yaml (see core/client_config.py).
This module only holds things that are the same for every client in one deployment.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Literal, Protocol

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
WEAK_SESSION_SECRETS = {"", "change-me", "changeme", "secret"}
MIN_SESSION_SECRET_LEN = 32
log = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Deployment-level settings. Values come from env vars or a local .env file."""

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")

    app_env: Literal["local", "test", "production", "aws", "railway", "demo"] = "local"
    env: str = ""
    log_level: str = "INFO"
    clients_dir: Path = PROJECT_ROOT / "clients"
    storage_backend: Literal["sqlite", "dynamodb"] = "sqlite"
    database_backend: Literal["sqlite", "postgresql"] = "sqlite"
    database_url: str = ""
    db_pool_min_size: int = 1
    db_pool_max_size: int = 5
    db_connect_timeout: int = 10
    db_statement_timeout_ms: int = 15000
    db_lock_timeout_ms: int = 5000
    db_tls_mode: str = "prefer"
    data_dir: Path = DEFAULT_DATA_DIR
    sqlite_path: Path | None = None
    session_secret: str = "change-me"
    # Alert runs + auto-resume sweep inside the web process (Railway). 0 = off (local: run by hand).
    alerts_every_minutes: int = 0
    trusted_proxy_hops: int = 1
    cors_origins: str = ""
    web_dist: Path = PROJECT_ROOT / "web" / "out"  # the built staff website (npm run build in web/)
    aws_region: str = "ap-south-1"

    @property
    def is_production(self) -> bool:
        return self.env.strip().lower() == "production" or self.app_env == "production"

    @model_validator(mode="after")
    def _resolve_sqlite_path(self) -> "Settings":
        if self.sqlite_path is None:
            self.sqlite_path = self.data_dir / "app.sqlite3"
        return self

    def validate_data_dir(self) -> None:
        """In production with SQLite, require DATA_DIR to be explicitly set and writable."""
        if not self.is_production or self.storage_backend != "sqlite":
            return
        if "data_dir" not in self.model_fields_set and "DATA_DIR" not in os.environ:
            msg = (
                f"Refusing to start in production without explicit DATA_DIR "
                f"(currently defaulting to {self.data_dir}). Mount a persistent volume (e.g. /app/data) and set DATA_DIR."
            )
            log.error(msg)
            raise RuntimeError(msg)
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(prefix=".write_check_", dir=str(self.data_dir))
            os.close(fd)
            Path(tmp).unlink(missing_ok=True)
        except OSError as exc:
            msg = f"Refusing to start in production: DATA_DIR '{self.data_dir}' is not writable ({exc})."
            log.error(msg)
            raise RuntimeError(msg) from exc

    @property
    def is_deployed(self) -> bool:
        """Running on a real server (Railway/AWS/production), not on a laptop or in tests."""
        return self.is_production or self.app_env in ("railway", "aws")

    def validate_session_secret(self) -> None:
        """SESSION_SECRET signs every login cookie and keys stored lead data (and is the backup key when
        BACKUP_ENCRYPTION_KEY is unset). On a server, refuse to start with the default or a short one."""
        if not self.is_deployed:
            return
        secret = self.session_secret.strip()
        if secret in WEAK_SESSION_SECRETS or len(secret) < MIN_SESSION_SECRET_LEN:
            msg = (f"Refusing to start: SESSION_SECRET is missing, the default, or shorter than "
                   f"{MIN_SESSION_SECRET_LEN} characters. Generate one with: "
                   f"python -c \"import secrets; print(secrets.token_urlsafe(32))\"")
            log.error(msg)
            raise RuntimeError(msg)

    def validate_database_config(self) -> None:
        """Fail closed if PostgreSQL is selected without valid DSN (never fall back to SQLite)."""
        if self.database_backend == "sqlite":
            return
        if not self.database_url.strip():
            raise RuntimeError("DATABASE_BACKEND=postgresql requires DATABASE_URL to be configured.")
        if not self.database_url.strip().startswith(("postgresql://", "postgres://")):
            raise RuntimeError("DATABASE_URL must use postgresql:// or postgres:// scheme.")
        if self.is_production and "sslmode=require" not in self.database_url and "sslmode=verify" not in self.database_url:
            if self.db_tls_mode not in ("require", "verify-ca", "verify-full"):
                raise RuntimeError("Production PostgreSQL requires TLS (sslmode=require/verify-full).")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached settings instance (call get_settings.cache_clear() in tests)."""
    return Settings()


# --------------------------------------------------------------------------- secrets


class SecretNotFound(KeyError):
    """Raised when a secret named in config cannot be resolved."""


class SecretResolver(Protocol):
    """Turns a secret *name* from client.yaml into its value."""

    def get(self, name: str) -> str: ...


def secret_name_to_env_var(name: str) -> str:
    """'truechoice/whatsapp_token' -> 'TRUECHOICE_WHATSAPP_TOKEN'."""
    return re.sub(r"[^A-Za-z0-9]", "_", name).upper()


class EnvSecretResolver:
    """Local/dev resolver: reads secrets from environment variables (.env is loaded first)."""

    def __init__(self, read_dotenv_file: bool = True) -> None:
        if read_dotenv_file:
            load_dotenv()

    def get(self, name: str) -> str:
        var = secret_name_to_env_var(name)
        value = os.environ.get(var, "")
        if not value:
            raise SecretNotFound(f"Secret '{name}' not set (expected env var {var})")
        return value


def load_dotenv(path: Path = PROJECT_ROOT / ".env") -> None:
    """Minimal .env loader (KEY=VALUE lines). Real env vars always win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
