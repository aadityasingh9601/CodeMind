import builtins
import os

import pytest

from codemind import guardrails, indexer, patch_rlm, rlm_engine


def _exec_setup(tmp_path):
    (tmp_path / "a.py").write_text("value=42\n")
    (tmp_path / ".env").write_text("KEY=1\n")
    code = rlm_engine.build_setup_code(str(tmp_path))
    ns = {"__builtins__": builtins.__dict__.copy()}
    exec(code, ns, ns)
    return code, ns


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


def test_jailed_open_enforces_denies_when_cwd_is_repo(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.txt").write_text("hello")
    (repo / ".env").write_text("SECRET=1")
    monkeypatch.chdir(repo)
    b = {"open": open, "__import__": __import__}
    guardrails._apply_repl_guardrails(b, str(repo))
    assert b["open"](str(repo / "ok.txt")).read() == "hello"
    with pytest.raises(PermissionError):
        b["open"](".env")
    with pytest.raises(PermissionError):
        b["open"](3, "w")


def test_setup_code_blocks_io_pathlib_and_reflection(tmp_path):
    code, ns = _exec_setup(tmp_path)
    b = ns["__builtins__"]
    with pytest.raises(ImportError):
        b["__import__"]("io")
    with pytest.raises(ImportError):
        b["__import__"]("pathlib")
    assert not hasattr(b["__import__"]("os.path"), "path")
    with pytest.raises(PermissionError):
        b["getattr"](1, "__class__")
    with pytest.raises(PermissionError):
        b["open"](3, "w")
    assert "path" not in guardrails._SAFE_OS_PROXY.__dict__


def test_jailed_open_excludes_cwd_outside_repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    (home / "secrets.json").write_text('{"openrouter": "SYNTHETIC_KEY"}')
    (repo / "ok.txt").write_text("safe")
    monkeypatch.chdir(home)
    b = {"open": open, "__import__": __import__}
    guardrails._apply_repl_guardrails(b, str(repo))
    assert b["open"](str(repo / "ok.txt")).read() == "safe"
    with pytest.raises(PermissionError):
        b["open"](str(home / "secrets.json"))


@pytest.mark.parametrize("snippet", [
    "import io; io.open('.env').read()",
    "import pathlib; pathlib.Path('x.txt').write_text('bad')",
    "from subprocess import run; run(['id'])",
    "(1).__class__.__mro__[1].__subclasses__()",
    "getattr(open, '__globals__')",
    "eval('1+1')",
    "setattr(answer, 'ready', True)",
    "import os; os.system('id')",
])
def test_validate_repl_code_rejects_dangerous_snippets(snippet):
    with pytest.raises(PermissionError):
        guardrails.validate_repl_code(snippet)


def test_validate_repl_code_allows_normal_snippets():
    guardrails.validate_repl_code(
        "paths = search_files_by_keyword('def')\n"
        "text = get_file_content(paths[0])\n"
        "answer['content'] = text[:200]\n"
        "answer['ready'] = True\n"
    )
    guardrails.validate_repl_code("# _CODEMIND_SETUP_CODE\nimport builtins as _b\n")
