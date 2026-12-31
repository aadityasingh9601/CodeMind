from types import SimpleNamespace

from codemind import config, db, router, session_store


def test_bootstrap_ask_resume_and_usage(isolated_env, monkeypatch, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    fake_result = router.RouterResult(
        answer="It defines x = 1.", tier="META", reason="test",
        answer_source="gauge_round_0", direct_input_tokens=12, direct_output_tokens=5,
        elapsed_seconds=0.25,
    )
    monkeypatch.setattr(router, "route_and_answer", lambda ctx, q: fake_result)

    cfg = config.Config()
    ws = session_store.bootstrap(str(repo), cfg, "sk-or-v1-fakekey")
    sid = ws.session_id
    assert ws.state_path.is_file()
    assert db.get_session(sid) is not None

    res = session_store.ask(ws, "What does main.py do?")
    assert res.answer == "It defines x = 1."
    assert len(db.list_messages(sid)) == 2
    assert db.usage_totals(sid)["total_tokens"] == 17
    session_store.close(ws)

    ws2 = session_store.bootstrap(str(repo), cfg, "sk-or-v1-fakekey", session_id=sid)
    assert ws2.session_id == sid
    assert "context_0" in ws2.rlm._persistent_env.locals
    session_store.close(ws2)

    assert session_store.delete_session(sid) is True
    assert db.get_session(sid) is None
    assert not ws.state_path.exists()


def test_refresh_index_updates_workspace_and_repl_context(isolated_env, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    ws = session_store.bootstrap(str(repo), config.Config(), "sk-or-v1-fakekey")
    try:
        assert ws.index["file_tree"] == ["main.py"]
        assert ws.rlm._persistent_env.locals["context"]["file_tree"] == ["main.py"]

        (repo / "new.py").write_text("y = 2\n")
        changed = session_store.refresh_index(ws, force=True)
        assert changed is True
        assert ws.index["file_tree"] == ["main.py", "new.py"]
        assert ws.router_ctx.light_index["file_tree"] == ["main.py", "new.py"]
        assert ws.rlm._persistent_env.locals["context"]["file_tree"] == ["main.py", "new.py"]
    finally:
        session_store.close(ws)


def test_ask_auto_refreshes_index_on_repo_change(isolated_env, monkeypatch, tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "main.py").write_text("x = 1\n")

    fake_result = router.RouterResult(
        answer="ok", tier="META", reason="test", answer_source="gauge_round_0",
    )
    monkeypatch.setattr(router, "route_and_answer", lambda ctx, q: fake_result)

    ws = session_store.bootstrap(str(repo), config.Config(), "sk-or-v1-fakekey")
    try:
        session_store.ask(ws, "q1")
        assert ws.index["file_tree"] == ["main.py"]

        (repo / "new.py").write_text("y = 2\n")
        session_store.ask(ws, "q2")
        assert ws.index["file_tree"] == ["main.py", "new.py"]
        assert ws.router_ctx.light_index["file_tree"] == ["main.py", "new.py"]
        assert ws.rlm._persistent_env.locals["context"]["file_tree"] == ["main.py", "new.py"]

        (repo / "new.py").unlink()
        session_store.ask(ws, "q3")
        assert ws.index["file_tree"] == ["main.py"]
        assert ws.rlm._persistent_env.locals["context"]["file_tree"] == ["main.py"]
    finally:
        session_store.close(ws)
