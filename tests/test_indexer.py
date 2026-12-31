import os

import pytest

from codemind import indexer


@pytest.fixture
def sample_repo(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("import os\nprint('hello')\n")
    (tmp_path / "src" / "skip.py").write_text("print('skip me')\n")
    (tmp_path / "README.md").write_text("# Demo\nA sample repo for tests.\n")
    (tmp_path / ".env").write_text("SECRET=supersecret\n")
    (tmp_path / "server.key").write_text("PRIVATE KEY\n")
    (tmp_path / ".codemindignore").write_text("# ignore generated\n*.generated.py\nsrc/skip.py\n")
    (tmp_path / "src" / "a.generated.py").write_text("x=1\n")
    (tmp_path.parent / "outside.txt").write_text("OUTSIDE SECRET\n")
    (tmp_path / "src" / "escape.txt").symlink_to(tmp_path.parent / "outside.txt")
    return tmp_path


def test_lightweight_index_excludes_secrets_ignored_and_symlinks(sample_repo):
    idx = indexer.build_lightweight_index(str(sample_repo))
    assert idx["repo_name"] == sample_repo.name
    assert idx["description"] == "A sample repo for tests."
    assert idx["file_tree"] == ["README.md", "src/app.py"]
    assert idx["files_metadata"]["src/app.py"]["language"] == "python"
    assert idx["files_metadata"]["src/app.py"]["imports"] == ["os"]
    assert "content" not in idx["files_metadata"]["src/app.py"]


def test_read_local_file_guardrails(sample_repo):
    assert indexer.read_local_file(str(sample_repo), "src/app.py").startswith("import os")
    assert indexer.read_local_file(str(sample_repo), ".env").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "server.key").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "src/skip.py").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "src/a.generated.py").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "src/escape.txt").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "../outside.txt").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(sample_repo), "/etc/passwd").startswith(indexer.BLOCKED_PREFIX)


def test_negation_in_codemindignore_cannot_override_builtin_denies(sample_repo):
    (sample_repo / ".codemindignore").write_text("!.env\n!src/skip.py\n")
    rules = indexer.load_ignore_rules(str(sample_repo))
    assert rules.should_skip(".env")
    assert not rules.should_skip("src/skip.py")


def test_search_respects_guardrails(sample_repo):
    hits = indexer.search_local_files(str(sample_repo), "OUTSIDE SECRET")
    assert hits == []
    assert "src/app.py" in indexer.search_local_files(str(sample_repo), "hello")


def test_binary_file_not_indexed_as_source(sample_repo):
    (sample_repo / "blob.bin").write_bytes(b"\x00\x01\x02\xff")
    idx = indexer.build_lightweight_index(str(sample_repo))
    assert "blob.bin" not in idx["file_tree"]


def test_read_local_file_blocks_symlink_to_sensitive_target(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".env").write_text("SECRET=supersecret\n")
    (repo / "link.py").symlink_to(repo / ".env")
    (repo / "ignored.txt").write_text("private\n")
    (repo / ".codemindignore").write_text("ignored.txt\n")
    (repo / "link_ignored.py").symlink_to(repo / "ignored.txt")
    assert indexer.read_local_file(str(repo), "link.py").startswith(indexer.BLOCKED_PREFIX)
    assert indexer.read_local_file(str(repo), "link_ignored.py").startswith(indexer.BLOCKED_PREFIX)
    assert "supersecret" not in indexer.get_multiple_files_local(str(repo), ["link.py"])["link.py"]
