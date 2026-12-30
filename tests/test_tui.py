from io import StringIO
from types import SimpleNamespace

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

    terminal = tui.TUI(_workspace(isolated_env, "ses_one", info.repo_hash), config.Config())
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
    terminal = tui.TUI(_workspace(isolated_env, "ses_cur", info.repo_hash), config.Config())
    terminal.console = Console(file=buf, force_terminal=False, width=120)
    assert terminal._handle_command("/rename Clean architecture questions") is False
    assert db.get_session("ses_cur")["title"] == "Clean architecture questions"
    assert "Clean architecture questions" in buf.getvalue()
