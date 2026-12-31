import os
import stat
from io import StringIO
from types import SimpleNamespace

import pytest
from rich.console import Console

from codemind import config, tui


def test_keyring_fallback_to_local_file(isolated_env, monkeypatch):
    monkeypatch.setenv("CODEMIND_OPENAI_API_KEY", "unused")
    import keyring
    monkeypatch.setattr(keyring, "set_password", lambda *a: (_ for _ in ()).throw(RuntimeError("No recommended backend")))

    where = config.store_api_key("sk-secret-123", "openai")
    assert where.startswith("file:")
    path = config.paths.config_dir() / "secrets.json"
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert config.resolve_api_key("openai") == "sk-secret-123"
    assert config.key_source("openai").startswith("file:")
    assert config.resolve_api_key("anthropic") is None
    assert "sk-secret-123" not in config.redact("error: sk-secret-123")
    assert "plaintext fallback" in where
    config.delete_api_key("openai")
    assert config.resolve_api_key("openai") is None


def test_secrets_file_tightened_from_loose_mode(isolated_env, monkeypatch):
    import keyring
    monkeypatch.setattr(keyring, "set_password", lambda *a: (_ for _ in ()).throw(RuntimeError("no backend")))
    path = config.paths.config_dir() / "secrets.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    os.chmod(path, 0o644)
    config.store_api_key("sk-secret-123", "openai")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_default_budget_and_security_policy():
    assert config.Config().max_budget == 2.0
    assert "read-only" in config.SECURITY_POLICY


def test_env_key_precedence_and_any_key(isolated_env, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env")
    assert config.resolve_api_key("openrouter") == "sk-or-env"
    assert config.key_source("openrouter") == "env:OPENROUTER_API_KEY"
    assert config.resolve_any_api_key() == ("openrouter", "sk-or-env")


def test_provider_defaults_and_models():
    assert config.DEFAULT_PROVIDER == "openrouter"
    assert config.DEFAULT_MODEL == "particle-ai/particle-1:free"
    assert config.PROVIDERS["openrouter"]["models"][:2] == [
        "particle-ai/particle-1:free",
        "nvidia/nemotron-3-ultra-550b-a55b:free",
    ]
    for pid, spec in config.PROVIDERS.items():
        assert spec["default_model"] in spec["models"]
        assert spec["key_url"].startswith("https://")
    assert config.provider_backend("google") == "gemini"


def test_connect_flow_sets_provider_model_and_key(isolated_env, monkeypatch):
    buf = StringIO()
    cfg = config.Config()
    saved = {}
    monkeypatch.setattr(config, "save_config", lambda c: saved.setdefault("cfg", c))
    monkeypatch.setattr(config, "store_api_key", lambda k, p: f"file:stored:{p}")
    monkeypatch.setattr(config, "resolve_api_key", lambda p=None: None)
    choices = iter(["anthropic", "claude-sonnet-4-5"])
    monkeypatch.setattr(tui, "choice", lambda **kw: next(choices))
    ws = SimpleNamespace(router_ctx=SimpleNamespace(cfg=cfg))
    terminal = tui.TUI(cfg, root=str(isolated_env), ws=ws)
    terminal.console = Console(file=buf, force_terminal=False, width=120)
    monkeypatch.setattr(terminal, "_prompt_secret", lambda text: "sk-ant-test")

    terminal._handle_command("/connect")
    out = buf.getvalue()
    assert "https://console.anthropic.com/settings/keys" in out
    assert cfg.provider == "anthropic"
    assert cfg.model == "claude-sonnet-4-5"
    assert "Connected:" in out
