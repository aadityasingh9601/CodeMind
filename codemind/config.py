"""Configuration + API key resolution for codemind.

Secrets are never written to config.toml or the SQLite DB. Precedence:
  1. Environment: OPENROUTER_API_KEY, then AI_API_KEY
  2. OS keyring (service "codemind", username "openrouter")
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codemind import paths

KEYRING_SERVICE = "codemind"
KEYRING_USER = "openrouter"
DEFAULT_MODEL = "particle-ai/particle-1:free"

MODEL_CHOICES: list[str] = [
    "particle-ai/particle-1:free",
    "inclusionai/ling-3.0-flash-fin:free",
    "qwen/qwen3-coder:free",
    "deepseek/deepseek-chat-v3-0324:free",
    "deepseek/deepseek-r1:free",
    "google/gemini-2.5-flash:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "mistralai/mistral-small-3.1-24b-instruct:free",
    "openai/gpt-4.1-mini",
    "anthropic/claude-sonnet-4",
]


@dataclass
class Config:
    model: str = DEFAULT_MODEL
    max_iterations: int = 8
    max_timeout: float = 240.0
    max_errors: int = 3
    max_tokens: int = 200_000
    max_budget: float | None = None
    max_session_queries: int = 200
    temperature: float = 0.2
    reindex_on_start: bool = False
    verbose: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


_INT_KEYS = {"max_iterations", "max_errors", "max_tokens", "max_session_queries"}
_FLOAT_KEYS = {"max_timeout", "max_budget", "temperature"}
_BOOL_KEYS = {"reindex_on_start", "verbose"}


def _coerce(key: str, value: Any) -> Any:
    if key in _INT_KEYS:
        return int(value)
    if key in _FLOAT_KEYS:
        return None if value is None else float(value)
    if key in _BOOL_KEYS:
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("1", "true", "yes", "on")
    return value


def load_config(config_path: Path | None = None) -> Config:
    cfg = Config()
    path = config_path or paths.config_file()
    if path.is_file():
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except (OSError, tomllib.TOMLDecodeError):
            data = {}
        section = data.get("codemind", data)
        if isinstance(section, dict):
            for key, value in section.items():
                if hasattr(cfg, key) and not key.startswith("_"):
                    try:
                        setattr(cfg, key, _coerce(key, value))
                    except (TypeError, ValueError):
                        pass
                else:
                    cfg.extra[key] = value

    for key in list(_INT_KEYS | _FLOAT_KEYS | _BOOL_KEYS) + ["model"]:
        env_name = "CODEMIND_" + key.upper()
        if env_name in os.environ:
            try:
                setattr(cfg, key, _coerce(key, os.environ[env_name]))
            except (TypeError, ValueError):
                pass
    return cfg


def save_config(cfg: Config, config_path: Path | None = None) -> Path:
    path = config_path or paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["[codemind]"]
    for key in (
        "model", "max_iterations", "max_timeout", "max_errors", "max_tokens",
        "max_budget", "max_session_queries", "temperature", "reindex_on_start", "verbose",
    ):
        value = getattr(cfg, key)
        if isinstance(value, bool):
            rendered = "true" if value else "false"
        elif value is None:
            rendered = '""'
        elif isinstance(value, str):
            rendered = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
        else:
            rendered = str(value)
        lines.append(f"{key} = {rendered}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def resolve_api_key() -> str | None:
    for env_name in ("OPENROUTER_API_KEY", "AI_API_KEY"):
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER) or None
    except Exception:
        return None


def store_api_key(api_key: str) -> None:
    api_key = api_key.strip()
    if not api_key:
        raise ValueError("API key must not be empty")
    import keyring

    keyring.set_password(KEYRING_SERVICE, KEYRING_USER, api_key)


def delete_api_key() -> None:
    import keyring

    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except keyring.errors.PasswordDeleteError:
        pass


def key_source() -> str:
    if os.environ.get("OPENROUTER_API_KEY", "").strip():
        return "env:OPENROUTER_API_KEY"
    if os.environ.get("AI_API_KEY", "").strip():
        return "env:AI_API_KEY"
    try:
        import keyring

        if keyring.get_password(KEYRING_SERVICE, KEYRING_USER):
            return f"keyring:{KEYRING_SERVICE}/{KEYRING_USER}"
    except Exception:
        pass
    return "none"


def redact(text: str, secret: str | None = None) -> str:
    """Remove known secret values from a string before logging/display."""
    secret = secret or resolve_api_key()
    if secret and len(secret) >= 6:
        text = text.replace(secret, "[REDACTED]")
    return text
