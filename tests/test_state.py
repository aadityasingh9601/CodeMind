from pathlib import Path

import pytest

from codemind import config, db, paths, repo as repo_mod


def test_xdg_paths_and_overrides(isolated_env):
    assert paths.data_dir() == isolated_env / "data"
    assert paths.config_dir() == isolated_env / "config"
    assert paths.db_path() == isolated_env / "data" / "codemind.db"
    assert paths.indexes_dir() == isolated_env / "data" / "indexes"
    assert paths.state_dir() == isolated_env / "state" / "codemind"


def test_config_env_precedence_and_save(isolated_env, monkeypatch):
    monkeypatch.setenv("CODEMIND_MODEL", "test/model")
    monkeypatch.setenv("CODEMIND_MAX_ITERATIONS", "4")
    cfg = config.load_config()
    assert cfg.model == "test/model"
    assert cfg.max_iterations == 4
    saved = config.save_config(cfg)
    assert saved.is_file()
    assert "test/model" in saved.read_text()


def test_key_source_env_and_redaction(isolated_env, monkeypatch):
    assert config.resolve_api_key() is None
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-secretvalue")
    assert config.resolve_api_key() == "sk-or-v1-secretvalue"
    assert config.key_source() == "env:OPENROUTER_API_KEY"
    assert "sk-or-v1-secretvalue" not in config.redact("error: sk-or-v1-secretvalue")


def test_detect_repo_root_and_index_cache(isolated_env):
    work = isolated_env / "work" / "nested"
    work.mkdir(parents=True)
    (isolated_env / "work" / ".git").mkdir()
    (isolated_env / "work" / "main.py").write_text("x = 1\n")
    assert repo_mod.detect_repo_root(work) == str(isolated_env / "work")

    info = repo_mod.ensure_index(repo_mod.detect_repo_root(work))
    assert info.built is True
    assert info.index_path.is_file()
    assert repo_mod.load_index(info.index_path)["file_tree"] == ["main.py"]

    cached = repo_mod.ensure_index(repo_mod.detect_repo_root(work))
    assert cached.built is False
    assert cached.repo_hash == info.repo_hash

    (isolated_env / "work" / "other.py").write_text("y = 2\n")
    forced = repo_mod.ensure_index(repo_mod.detect_repo_root(work), force=True)
    assert forced.built is True
    assert "other.py" in repo_mod.load_index(forced.index_path)["file_tree"]


def test_db_sessions_messages_and_usage(isolated_env):
    db.init_db()
    repo_mod.ensure_index(str(isolated_env))
    repo_id = "repo_" + repo_mod.repo_hash(str(isolated_env))
    sid = "ses_test1"
    db.create_session(sid, repo_id, "title", "model", "/tmp/state.dill")
    db.add_message(sid, "user", "question")
    db.add_message(sid, "assistant", "answer")
    db.add_usage(sid, "question", "META", "model", 10, 4, iterations=0, duration_ms=500)
    db.add_usage(sid, "question2", "RLM", "model", 100, 20, iterations=3, duration_ms=2000)

    assert len(db.list_messages(sid)) == 2
    totals = db.usage_totals(sid)
    assert totals == {"queries": 2, "input_tokens": 110, "output_tokens": 24, "total_tokens": 134, "duration_ms": 2500}
    rows = db.list_sessions(repo_hash=repo_mod.repo_hash(str(isolated_env)))
    assert rows[0]["id"] == sid
    assert rows[0]["message_count"] == 2
    assert rows[0]["total_tokens"] == 134


def test_rename_session(isolated_env):
    db.init_db()
    repo_mod.ensure_index(str(isolated_env))
    repo_id = "repo_" + repo_mod.repo_hash(str(isolated_env))
    sid = "ses_rename"
    db.create_session(sid, repo_id, "Old name", "model", "/tmp/state.dill")
    db.rename_session(sid, "  New name  ")
    assert db.get_session(sid)["title"] == "New name"
