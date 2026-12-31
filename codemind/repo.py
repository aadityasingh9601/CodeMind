"""Local repository detection and lightweight-index cache management."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from codemind import db, paths
from codemind import indexer


@dataclass
class RepoInfo:
    root: str
    repo_hash: str
    name: str
    index_path: Path
    head_sha: str | None
    built: bool = False


def detect_repo_root(start: str | os.PathLike[str] | None = None) -> str | None:
    """Walk up from `start` (default cwd) looking for a `.git` marker.

    Returns the realpath of the repo root, or None when no git root is found.
    """
    cur = Path(start or os.getcwd()).expanduser().resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / ".git").exists():
            return str(candidate)
    return None


def resolve_repo_root(
    explicit: str | os.PathLike[str] | None = None,
    start: str | os.PathLike[str] | None = None,
) -> str:
    """Resolve repo root: explicit path > nearest .git > cwd."""
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise NotADirectoryError(f"Not a directory: {explicit}")
        return str(root)
    detected = detect_repo_root(start)
    if detected:
        return detected
    return str(Path(start or os.getcwd()).expanduser().resolve())


def repo_hash(repo_root: str) -> str:
    return hashlib.sha256(os.path.realpath(repo_root).encode("utf-8")).hexdigest()[:16]


def _git_head_sha(repo_root: str) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", repo_root, "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if out.returncode == 0:
            return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def index_path_for(repo_root: str) -> Path:
    return paths.indexes_dir() / repo_hash(repo_root) / "codebase_lightweight.json"


def _index_fresh(row, root: str, head_sha: str | None, force: bool) -> bool:
    if force or row is None:
        return False
    index_file = Path(row["index_path"])
    if not index_file.is_file():
        return False
    if row["head_sha"] != head_sha and head_sha is not None:
        return False
    mtime = row["indexed_mtime"]
    if mtime is None:
        return False
    newest, count = _scan_freshness(root)
    if count != row["file_count"]:
        return False
    return newest is None or newest <= mtime


def _scan_freshness(root: str) -> tuple[float | None, int]:
    newest = None
    count = 0
    rules = indexer.load_ignore_rules(root)
    ignore_file = os.path.join(root, indexer.IGNORE_FILE)
    if os.path.isfile(ignore_file):
        try:
            newest = os.path.getmtime(ignore_file)
        except OSError:
            pass
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
        kept = []
        for d in dirnames:
            rel = f"{rel_dir}/{d}".strip("/") if rel_dir else d
            if rules.should_skip(rel):
                continue
            kept.append(d)
        dirnames[:] = kept
        for fname in filenames:
            rel = f"{rel_dir}/{fname}".strip("/") if rel_dir else fname
            if rules.should_skip(rel):
                continue
            abs_path = os.path.join(dirpath, fname)
            if os.path.islink(abs_path):
                continue
            count += 1
            try:
                m = os.path.getmtime(abs_path)
                if newest is None or m > newest:
                    newest = m
            except OSError:
                pass
    return newest, count


def ensure_index(
    repo_root: str,
    force: bool = False,
    db_path: Path | None = None,
) -> RepoInfo:
    """Ensure a cached lightweight index exists for `repo_root`; return RepoInfo."""
    root = os.path.realpath(repo_root)
    if not os.path.isdir(root):
        raise NotADirectoryError(f"Not a directory: {repo_root}")
    paths.ensure_dirs()
    db.init_db(db_path)
    rhash = repo_hash(root)
    head = _git_head_sha(root)
    idx_path = index_path_for(root)
    row = db.get_repo_by_hash(rhash, db_path=db_path)

    built = False
    if _index_fresh(row, root, head, force):
        data = _load_index(Path(row["index_path"]))
        repo_id = row["id"]
        newest = row["indexed_mtime"]
    else:
        data = indexer.build_lightweight_index(root)
        idx_path.parent.mkdir(parents=True, exist_ok=True)
        idx_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        repo_id = row["id"] if row else "repo_" + rhash
        newest, _ = _scan_freshness(root)
        db.upsert_repo(
            repo_id=repo_id,
            root_path=root,
            repo_hash=rhash,
            name=data["repo_name"],
            index_path=str(idx_path),
            head_sha=head,
            file_count=len(data["file_tree"]),
            indexed_mtime=newest,
            db_path=db_path,
        )
        built = True

    return RepoInfo(
        root=root,
        repo_hash=rhash,
        name=data["repo_name"],
        index_path=idx_path,
        head_sha=head,
        built=built,
    )


def _load_index(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def load_index(index_path: str | Path) -> dict:
    return _load_index(Path(index_path))
