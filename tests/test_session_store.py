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
