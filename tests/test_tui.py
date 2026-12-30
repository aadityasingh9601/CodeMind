from io import StringIO
from types import SimpleNamespace

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from codemind import config, db, repo as repo_mod, session_store, tui


def _workspace(root, session_id, hash_):
    return session_store.Workspace(
        repo=SimpleNamespace(root=str(root), repo_hash=hash_, name=root.name, head_sha=None),
        index={"file_tree": []},
        cfg=config.Config(),
        api_key="test-key",
        rlm=None,
        session_id=session_id,
        state_path=root / "env.dill",
        router_ctx=None,
    )


def test_sessions_picker_resumes_selected_session(isolated_env, monkeypatch):
    db.init_db()
    info = repo_mod.ensure_index(str(isolated_env))
    repo_id = "repo_" + info.repo_hash
    db.create_session("ses_one", repo_id, "First chat", "model", "/tmp/one.dill")
    db.create_session("ses_two", repo_id, "Second chat", "model", "/tmp/two.dill")
    db.add_message("ses_two", "user", "previous question")
    db.add_message("ses_two", "assistant", "previous answer")

    buf = StringIO()
    monkeypatch.setattr(session_store, "close", lambda ws: None)
    monkeypatch.setattr(session_store, "bootstrap", lambda *a, **kw: _workspace(isolated_env, kw["session_id"], info.repo_hash))
    captured = {}

    def fake_choice(message, options, default=None, **kwargs):
        captured["options"] = options
        captured["default"] = default
        return "ses_two"

    monkeypatch.setattr(tui, "choice", fake_choice)

    terminal = tui.TUI(config.Config(), ws=_workspace(isolated_env, "ses_one", info.repo_hash))
    terminal.console = Console(file=buf, force_terminal=False, width=120)
    terminal._pick_session()

    assert terminal.ws.session_id == "ses_two"
    assert len(captured["options"]) == 3
    assert "First chat" in captured["options"][0][1]
    assert "Second chat" in captured["options"][1][1]
    assert captured["options"][2][0] == "__cancel__"
    out = buf.getvalue()
    assert "Resumed conversation" in out
    assert "previous question" in out
    assert "previous answer" in out


def test_rename_command_updates_current_session(isolated_env):
    db.init_db()
    info = repo_mod.ensure_index(str(isolated_env))
    repo_id = "repo_" + info.repo_hash
    db.create_session("ses_cur", repo_id, "Old name", "model", "/tmp/cur.dill")

    buf = StringIO()
    terminal = tui.TUI(config.Config(), ws=_workspace(isolated_env, "ses_cur", info.repo_hash))
    terminal.console = Console(file=buf, force_terminal=False, width=120)
    assert terminal._handle_command("/rename Clean architecture questions") is False
    assert db.get_session("ses_cur")["title"] == "Clean architecture questions"
    assert "Clean architecture questions" in buf.getvalue()


def test_model_picker_selects_model(isolated_env, monkeypatch):
    saved = {}
    monkeypatch.setattr(config, "save_config", lambda cfg: saved.setdefault("cfg", cfg))
    monkeypatch.setattr(tui, "choice", lambda **kw: "qwen/qwen3-coder:free")
    buf = StringIO()
    ws = _workspace(isolated_env, "ses_cur", "hash")
    ws.router_ctx = SimpleNamespace(cfg=ws.cfg)
    terminal = tui.TUI(ws.cfg, ws=ws)
    terminal.console = Console(file=buf, force_terminal=False, width=120)

    assert terminal._handle_command("/model") is False
    assert ws.cfg.model == "qwen/qwen3-coder:free"
    assert saved["cfg"].model == "qwen/qwen3-coder:free"


def test_model_picker_esc_cancel(isolated_env, monkeypatch):
    monkeypatch.setattr(tui, "choice", lambda **kw: None)
    buf = StringIO()
    ws = _workspace(isolated_env, "ses_cur", "hash")
    ws.router_ctx = SimpleNamespace(cfg=ws.cfg)
    terminal = tui.TUI(ws.cfg, ws=ws)
    terminal.console = Console(file=buf, force_terminal=False, width=120)

    assert terminal._handle_command("/model") is False
    assert ws.cfg.model == config.DEFAULT_MODEL
    assert "Cancelled." in buf.getvalue()


def test_choice_esc_and_arrow_selection():
    with create_pipe_input() as pi:
        pi.send_text("\x1b")
        assert tui.choice("Pick:", [("a", "Alpha"), ("b", "Beta")], default="a",
                          input=pi, output=DummyOutput()) is None

    with create_pipe_input() as pi:
        pi.send_text("\x1b[B\r")
        assert tui.choice("Pick:", [("a", "Alpha"), ("b", "Beta")], default="a",
                          input=pi, output=DummyOutput()) == "b"
