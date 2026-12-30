import builtins
import os

import pytest

from codemind import guardrails, indexer, rlm_engine


def test_jailed_open_blocks_write_outside_and_sensitive(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.txt").write_text("hello")
    (repo / ".env").write_text("SECRET=1")
    b = {
        "open": open,
        "__import__": __import__,
        "setattr": setattr,
        "delattr": delattr,
        "eval": None,
        "exec": None,
    }
    ignore = indexer.load_ignore_rules(str(repo)).serialized_patterns()
    guardrails._apply_repl_guardrails(b, str(repo), ignore)

    assert b["open"](str(repo / "ok.txt")).read() == "hello"
    with pytest.raises(PermissionError):
        b["open"](str(repo / "ok.txt"), "w")
    with pytest.raises(PermissionError):
        b["open"](str(repo / ".env"))
    with pytest.raises(PermissionError):
        b["open"]("/etc/passwd")
    with pytest.raises(ImportError):
        b["__import__"]("shutil")
    assert "setattr" not in b and "delattr" not in b


def test_safe_os_hides_secret_env(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-supersecret")
    monkeypatch.setenv("PLAIN_VAR", "visible")
    safe = guardrails._build_safe_os()
    assert "OPENROUTER_API_KEY" not in safe.environ
    assert safe.environ["PLAIN_VAR"] == "visible"
    assert not hasattr(safe, "system")
    assert not hasattr(safe, "environ") or isinstance(safe.environ, dict)


def test_setup_code_allows_guarded_reads_and_blocks_bad_calls(tmp_path):
    (tmp_path / "a.py").write_text("value=42\n")
    (tmp_path / ".env").write_text("KEY=1\n")
    code = rlm_engine.build_setup_code(str(tmp_path))
    ns = {"__builtins__": builtins.__dict__.copy()}
    exec(code, ns, ns)
    assert ns["get_file_content"]("a.py") == "value=42\n"
    assert ns["get_file_content"](".env").startswith(indexer.BLOCKED_PREFIX)
    assert ns["get_multiple_files"](["a.py"])["a.py"] == "value=42\n"
    assert "a.py" in ns["search_files_by_keyword"]("value")
