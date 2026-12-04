from __future__ import annotations

from functools import lru_cache
import logging
import os
from pathlib import Path

from pydantic import BaseModel

_config_logger = logging.getLogger("stackforge.config")


def _load_dotenv() -> None:
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv()


def normalize_database_url(raw_url: str) -> str:
    """Normalize hosted PostgreSQL URIs (`postgres://` / `postgresql://`) for SQLAlchemy psycopg3."""
    url = (raw_url or "").strip() or "sqlite:///./stackforge.db"
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def resolve_runtime_mode() -> str:
    """
    Explicit runtime operating mode:
    - LOCAL: Windows desktop / local SQLite + background asyncio scheduler + optional local_dev_host convenience
    - HOSTED_FREE: Hosted web deployment (e.g. Render + Neon) with mandatory external PostgreSQL, mandatory auth, request-driven TTL refresh
    """
    explicit = (os.getenv("STACKFORGE_RUNTIME_MODE") or "").strip().upper()
    if explicit in ("LOCAL", "HOSTED_FREE"):
        return explicit
    if (os.getenv("RENDER") or "").strip().lower() == "true" or (os.getenv("RENDER_EXTERNAL_URL") or "").strip():
        return "HOSTED_FREE"
    return "LOCAL"


def is_auth_required() -> bool:
    if resolve_runtime_mode() == "HOSTED_FREE":
        return True
    raw = (os.getenv("STACKFORGE_REQUIRE_AUTH") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def get_database_url() -> str:
    return normalize_database_url(os.getenv("DATABASE_URL", "sqlite:///./stackforge.db"))


def validate_runtime_configuration(database_url: str | None = None) -> list[str]:
    mode = resolve_runtime_mode()
    db_url = normalize_database_url(database_url or get_database_url())
    if mode == "HOSTED_FREE" and db_url.startswith("sqlite") and os.getenv("STACKFORGE_ALLOW_EPHEMERAL_SQLITE") != "1":
        raise RuntimeError(
            "HOSTED_FREE runtime mode requires persistent external PostgreSQL DATABASE_URL (e.g., Neon); "
            "ephemeral container SQLite is blocked."
        )
    warnings: list[str] = []
    vault_key = (os.getenv("STACKFORGE_VAULT_KEY") or "").strip()
    if mode == "HOSTED_FREE" and not vault_key:
        msg = "STACKFORGE_VAULT_KEY is unset in HOSTED_FREE mode; UI credential persistence is limited to env vars."
        if os.getenv("STACKFORGE_STRICT_ENV") == "1":
            raise RuntimeError(msg)
        warnings.append(msg)
    cors_raw = os.getenv("CORS_ORIGINS", "")
    if "*" in [c.strip() for c in cors_raw.split(",") if c.strip()]:
        msg = "CORS_ORIGINS contains wildcard '*' which is discouraged alongside authenticated cookies."
        warnings.append(msg)
    for w in warnings:
        _config_logger.warning(w)
    return warnings


def _default_cors_origins() -> list[str]:
    base = [
        o.strip()
        for o in os.getenv(
            "CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:5174,http://127.0.0.1:5174",
        ).split(",")
        if o.strip()
    ]
    render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
    if render_url and render_url not in base:
        base.append(render_url)
    return base


class Settings(BaseModel):
    runtime_mode: str = resolve_runtime_mode()
    database_url: str = get_database_url()
    cors_origins: list[str] = _default_cors_origins()
    steam_api_key: str | None = os.getenv("STEAM_API_KEY") or None
    faceit_api_key: str | None = os.getenv("FACEIT_API_KEY") or None
    leetify_api_key: str | None = os.getenv("LEETIFY_API_KEY") or None
    provider_timeout_seconds: float = float(os.getenv("PROVIDER_TIMEOUT_SECONDS", "4.0"))
    provider_cache_ttl_seconds: int = int(os.getenv("PROVIDER_CACHE_TTL_SECONDS", "900"))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
