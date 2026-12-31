"""Configuration + API key resolution for codemind.

Secrets are never written to config.toml or the SQLite DB.
Precedence (per provider):
  1. Environment variable (provider-specific, e.g. OPENROUTER_API_KEY)
  2. OS keyring (service "codemind", username = provider id)
  3. Local secrets file: $XDG_CONFIG_HOME/codemind/secrets.json (mode 0600)
"""

from __future__ import annotations

import json
import os
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from codemind import paths

KEYRING_SERVICE = "codemind"
DEFAULT_PROVIDER = "openrouter"
SECURITY_POLICY = "in-process read-only; deny: write, exec, network, secrets"

PROVIDERS: dict[str, dict[str, Any]] = {
    "openrouter": {
        "name": "OpenRouter",
        "backend": "openrouter",
        "env_vars": ["OPENROUTER_API_KEY", "AI_API_KEY"],
        "keyring_user": "openrouter",
        "key_url": "https://openrouter.ai/settings/keys",
        "default_model": "particle-ai/particle-1:free",
        "models": [
            "particle-ai/particle-1:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
            "prime-intellect/intellect-4:free",
            "liquid/lfm-3-1.7b:free",
            ],
    },
    "openai": {
        "name": "OpenAI",
        "backend": "openai",
        "env_vars": ["OPENAI_API_KEY"],
        "keyring_user": "openai",
        "key_url": "https://platform.openai.com/api-keys",
        "default_model": "gpt-4.1-mini",
        "models": [
            "gpt-4.1-mini",
            "gpt-4.1",
            "gpt-4o-mini",
            "gpt-4o",
            "o4-mini",
        ],
    },
    "anthropic": {
        "name": "Anthropic",
        "backend": "anthropic",
        "env_vars": ["ANTHROPIC_API_KEY"],
        "keyring_user": "anthropic",
        "key_url": "https://console.anthropic.com/settings/keys",
        "default_model": "claude-sonnet-4-6",
        "models": [
            "claude-sonnet-4-6",
            "claude-sonnet-5-5",
            "claude-sonnet-5-6",
            "claude-haiku-4-5",
            "claude-opus-4-6",
            "claude-opus-5-5",
            "claude-opus-5-6",
        ],
    },
    "google": {
        "name": "Google",
        "backend": "gemini",
        "env_vars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "keyring_user": "google",
        "key_url": "https://aistudio.google.com/app/apikey",
        "default_model": "gemini-3.5-flash-lite",
        "models": [
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "google/gemma-4-31b-it:free"
        ],
    },
}

DEFAULT_MODEL = PROVIDERS[DEFAULT_PROVIDER]["default_model"]
# Back-compat alias.
MODEL_CHOICES = PROVIDERS["openrouter"]["models"]
KEYRING_USER = PROVIDERS["openrouter"]["keyring_user"]


@dataclass
class Config:
    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    max_iterations: int = 8
    max_timeout: float = 240.0
    max_errors: int = 3
    max_tokens: int = 200_000
    max_budget: float | None = 2.0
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
        return None if value is None or value == "" else float(value)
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

    for key in list(_INT_KEYS | _FLOAT_KEYS | _BOOL_KEYS) + ["model", "provider"]:
        env_name = "CODEMIND_" + key.upper()
        if env_name in os.environ:
            try:
                setattr(cfg, key, _coerce(key, os.environ[env_name]))
            except (TypeError, ValueError):
                pass
    if cfg.provider not in PROVIDERS:
        cfg.provider = DEFAULT_PROVIDER
    return cfg


def save_config(cfg: Config, config_path: Path | None = None) -> Path:
    path = config_path or paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ["[codemind]"]
    for key in (
        "provider", "model", "max_iterations", "max_timeout", "max_errors", "max_tokens",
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


def provider_spec(provider: str | None = None) -> dict[str, Any]:
    return PROVIDERS.get(provider or DEFAULT_PROVIDER, PROVIDERS[DEFAULT_PROVIDER])


def provider_backend(provider: str | None = None) -> str:
    return str(provider_spec(provider)["backend"])


def _secrets_path() -> Path:
    return paths.config_dir() / "secrets.json"


def _load_secrets() -> dict[str, str]:
    path = _secrets_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_secrets(data: dict[str, str]) -> Path:
    path = _secrets_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, stat.S_IRWXU)
    except OSError:
        pass
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    fd = os.open(
        str(path),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        stat.S_IRUSR | stat.S_IWUSR,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=2) + "\n")
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return path


def resolve_api_key(provider: str | None = None) -> str | None:
    spec = provider_spec(provider)
    for env_name in spec["env_vars"]:
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    keyring_user = spec["keyring_user"]
    try:
        import keyring

        value = keyring.get_password(KEYRING_SERVICE, keyring_user)
        if value and value.strip():
            return value.strip()
    except Exception:
        pass
    value = _load_secrets().get(keyring_user, "").strip()
    return value or None


def resolve_any_api_key() -> tuple[str, str] | None:
    """Return (provider, api_key) for the first configured provider."""
    for pid in PROVIDERS:
        key = resolve_api_key(pid)
        if key:
            return pid, key
    return None


def store_api_key(api_key: str, provider: str | None = None) -> str:
    api_key = api_key.strip()
    if not api_key:
        raise ValueError("API key must not be empty")
    spec = provider_spec(provider)
    keyring_user = spec["keyring_user"]
    # Prefer OS keyring when a backend is available.
    try:
        import keyring

        keyring.set_password(KEYRING_SERVICE, keyring_user, api_key)
        return f"keyring:{KEYRING_SERVICE}/{keyring_user}"
    except Exception:
        # Fall back to a local chmod-600 secrets file under XDG config.
        data = _load_secrets()
        data[keyring_user] = api_key
        path = _save_secrets(data)
        return f"file:{path} (plaintext fallback; no OS keyring backend)"


def delete_api_key(provider: str | None = None) -> None:
    spec = provider_spec(provider)
    keyring_user = spec["keyring_user"]
    try:
        import keyring

        try:
            keyring.delete_password(KEYRING_SERVICE, keyring_user)
        except Exception:
            pass
    except Exception:
        pass
    data = _load_secrets()
    if keyring_user in data:
        del data[keyring_user]
        _save_secrets(data)


def key_source(provider: str | None = None) -> str:
    spec = provider_spec(provider)
    for env_name in spec["env_vars"]:
        if os.environ.get(env_name, "").strip():
            return f"env:{env_name}"
    keyring_user = spec["keyring_user"]
    try:
        import keyring

        value = keyring.get_password(KEYRING_SERVICE, keyring_user)
        if value and value.strip():
            return f"keyring:{KEYRING_SERVICE}/{keyring_user}"
    except Exception:
        pass
    value = _load_secrets().get(keyring_user, "").strip()
    if value:
        return f"file:{_secrets_path()}"
    return "none"


def redact(text: str, secret: str | None = None) -> str:
    """Remove known secret values from a string before logging/display."""
    secrets: list[str] = []
    if secret:
        secrets.append(secret)
    for spec in PROVIDERS.values():
        for env_name in spec["env_vars"]:
            val = os.environ.get(env_name, "").strip()
            if val:
                secrets.append(val)
    for val in _load_secrets().values():
        if isinstance(val, str) and val.strip():
            secrets.append(val.strip())
    for value in secrets:
        if value and len(value) >= 6 and value in text:
            text = text.replace(value, "[REDACTED]")
    return text
