import pytest


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEMIND_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("CODEMIND_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("AI_API_KEY", raising=False)
    return tmp_path
