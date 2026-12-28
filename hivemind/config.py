"""Runtime configuration, read from environment variables.

All runtime state lives in ``HIVEMIND_DATA_DIR`` which defaults to a folder in the
user's home directory, never inside the source repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATA_DIR = Path.home() / ".hivemind-mcp" / "brain"

SOURCES = ("chatgpt", "gemini", "grok", "claude", "user", "war-room")

# Sensible caps so every AI gets clean, short facts instead of giant dumps.
MAX_ENTRY_CHARS = 1000
MAX_TASK_TEXT_CHARS = 4000
MAX_QUESTION_CHARS = 4000


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    api_token: str | None
    host: str
    port: int
    request_timeout: float
    max_tokens: int
    oauth_resource: str = ""
    oauth_issuer: str = ""
    oauth_jwks: str = ""
    oauth_subject: str = ""

    allowed_origins: tuple[str, ...] = ()
    trusted_proxies: tuple[str, ...] = ()
    oauth_allow_es256: bool = False
    oauth_max_lifetime: int | None = None

    @property
    def is_local_only(self) -> bool:
        return self.host in {"127.0.0.1", "localhost", "::1"}


def load_settings() -> Settings:
    def csv(name):
        return tuple(x.strip() for x in os.getenv(name, "").split(",") if x.strip())

    cap = os.getenv("HIVEMIND_OAUTH_MAX_LIFETIME", "").strip()
    data_dir = os.environ.get("HIVEMIND_DATA_DIR", "").strip()
    token = os.environ.get("HIVEMIND_API_TOKEN", "").strip() or None
    return Settings(
        data_dir=Path(data_dir).expanduser() if data_dir else DEFAULT_DATA_DIR,
        api_token=token,
        host=os.environ.get("HIVEMIND_HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=_env_int("HIVEMIND_PORT", 8765),
        request_timeout=_env_float("HIVEMIND_REQUEST_TIMEOUT", 90.0),
        max_tokens=_env_int("HIVEMIND_MAX_TOKENS", 1500),
        allowed_origins=csv("HIVEMIND_ALLOWED_ORIGINS"),
        trusted_proxies=csv("HIVEMIND_TRUSTED_PROXIES"),
        oauth_allow_es256=os.getenv("HIVEMIND_OAUTH_ALLOW_ES256", "").lower() in {"1", "true"},
        oauth_max_lifetime=int(cap) if cap else None,
        oauth_resource=os.environ.get("HIVEMIND_OAUTH_RESOURCE", "").strip(),
        oauth_issuer=os.environ.get("HIVEMIND_OAUTH_ISSUER", "").strip(),
        oauth_jwks=os.environ.get("HIVEMIND_OAUTH_JWKS", "").strip(),
        oauth_subject=os.environ.get("HIVEMIND_OAUTH_SUBJECT", "").strip(),
    )
