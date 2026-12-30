from types import SimpleNamespace

from codemind import router


def _ctx(repo_root, index, monkeypatch):
    cfg = SimpleNamespace(model="test/model", max_iterations=8, max_timeout=240, max_errors=3, max_tokens=10000, max_budget=None, temperature=0.2)
    return router.RouterContext(
        repo_root=str(repo_root),
        light_index=index,
        cfg=cfg,
        api_key="sk-test",
        rlm=SimpleNamespace(completion=lambda **kw: None),
    )


def test_heuristic_routes():
    cat, _ = router.heuristic_route("How many files are in this repo?")
    assert cat == "META"
    cat, _ = router.heuristic_route("Explain the architecture and data flow")
    assert cat == "RLM"
    cat, _ = router.heuristic_route("Where is the login button text defined?")
    assert cat is None


def test_meta_uses_index_only(monkeypatch):
    index = {
        "repo_name": "demo",
        "description": "demo repo",
        "file_tree": ["src/a.py", "src/b.py"],
        "files_metadata": {
            "src/a.py": {"language": "python", "size_lines": 10, "imports": []},
            "src/b.py": {"language": "python", "size_lines": 5, "imports": []},
        },
    }
    ctx = _ctx("/nonexistent", index, monkeypatch)
    client = SimpleNamespace(model_input_tokens={"m": 5}, model_output_tokens={"m": 2})

    def fake_complete(msgs, model):
        client.model_input_tokens["m"] += 10
        client.model_output_tokens["m"] += 3
        return "ANSWER: 2 files"

    client.completion = fake_complete
    monkeypatch.setattr(router, "_client", lambda c: client)
    result = router.route_and_answer(ctx, "How many files are in this repo?")
    assert result.tier == "META"
    assert result.answer == "2 files"
    assert result.input_tokens == 10
    assert result.output_tokens == 3


def test_direct_retrieves_only_needed_file_from_disk(tmp_path, monkeypatch):
    (tmp_path / "target.py").write_text("SPECIAL_TOKEN = 1\n")
    index = {
        "repo_name": "demo",
        "description": "demo repo",
        "file_tree": ["target.py"],
        "files_metadata": {"target.py": {"language": "python", "size_lines": 1, "imports": []}},
    }
    ctx = _ctx(tmp_path, index, monkeypatch)
    responses = iter(["NEED_FILES:target.py", "ANSWER: SPECIAL_TOKEN is 1"])
    client = SimpleNamespace(model_input_tokens={"m": 3}, model_output_tokens={"m": 2}, completion=lambda msgs, model: next(responses))
    monkeypatch.setattr(router, "_client", lambda c: client)
    result = router.route_and_answer(ctx, "What is SPECIAL_TOKEN in target.py?")
    assert result.tier == "DIRECT"
    assert result.answer == "SPECIAL_TOKEN is 1"
    assert result.evidence_paths == ["target.py"]


def test_parse_response_rejects_invented_paths():
    assert router._parse_response("NEED_FILES:../../etc/passwd", ["a.py"])[0] == "UNSURE"
    assert router._parse_response("ANSWER: here", ["a.py"]) == ("ANSWER", ["here"])
