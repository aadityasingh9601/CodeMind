"""SQLite state store for codemind (WAL mode, single local DB).

Stores repos, sessions, chat messages and per-query token usage. Large
blobs (RLM REPL dill, lightweight codebase JSON) are stored as files;
their paths are recorded here.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from codemind import paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    id TEXT PRIMARY KEY,
    root_path TEXT NOT NULL,
    repo_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    index_path TEXT NOT NULL,
    head_sha TEXT,
    last_indexed_at TEXT,
    indexed_mtime REAL,
    file_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL REFERENCES repos(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    dill_path TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_sessions_repo ON sessions(repo_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    tier TEXT NOT NULL,
    answer_source TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    iterations INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_session ON usage(session_id, id);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or paths.db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


@contextmanager
def connect(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = _connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)


# ---------------------------------------------------------------------------
# Repos
# ---------------------------------------------------------------------------

def upsert_repo(
    repo_id: str,
    root_path: str,
    repo_hash: str,
    name: str,
    index_path: str,
    head_sha: str | None,
    file_count: int,
    indexed_mtime: float | None = None,
    db_path: Path | None = None,
) -> None:
    ts = now_iso()
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO repos (id, root_path, repo_hash, name, index_path,
                   head_sha, last_indexed_at, indexed_mtime, file_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(repo_hash) DO UPDATE SET
                   root_path=excluded.root_path,
                   name=excluded.name,
                   index_path=excluded.index_path,
                   head_sha=excluded.head_sha,
                   last_indexed_at=excluded.last_indexed_at,
                   indexed_mtime=excluded.indexed_mtime,
                   file_count=excluded.file_count""",
            (repo_id, root_path, repo_hash, name, index_path, head_sha, ts, indexed_mtime, file_count),
        )


def get_repo_by_hash(repo_hash: str, db_path: Path | None = None) -> sqlite3.Row | None:
    with connect(db_path) as conn:
        return conn.execute("SELECT * FROM repos WHERE repo_hash = ?", (repo_hash,)).fetchone()


def get_repo_by_id(repo_id: str, db_path: Path | None = None) -> sqlite3.Row | None:
    with connect(db_path) as conn:
        return conn.execute("SELECT * FROM repos WHERE id = ?", (repo_id,)).fetchone()


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------

def create_session(
    session_id: str,
    repo_id: str,
    title: str,
    model: str,
    dill_path: str,
    db_path: Path | None = None,
) -> None:
    ts = now_iso()
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO sessions (id, repo_id, title, model, created_at,
                   updated_at, dill_path, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
            (session_id, repo_id, title, model, ts, ts, dill_path),
        )


def touch_session(session_id: str, db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE sessions SET updated_at = ? WHERE id = ?",
            (now_iso(), session_id),
        )


def rename_session(session_id: str, title: str, db_path: Path | None = None) -> None:
    title = title.strip()
    if not title:
        raise ValueError("Session name must not be empty")
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE sessions SET title = ?, updated_at = ? WHERE id = ?",
            (title, now_iso(), session_id),
        )


def update_session_dill(session_id: str, dill_path: str, db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "UPDATE sessions SET dill_path = ?, updated_at = ? WHERE id = ?",
            (dill_path, now_iso(), session_id),
        )


def get_session(session_id: str, db_path: Path | None = None) -> sqlite3.Row | None:
    with connect(db_path) as conn:
        return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


def list_sessions(
    repo_hash: str | None = None,
    limit: int = 50,
    db_path: Path | None = None,
) -> list[sqlite3.Row]:
    with connect(db_path) as conn:
        if repo_hash:
            return conn.execute(
                """SELECT s.*, r.name AS repo_name, r.root_path AS repo_path,
                          (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count,
                          (SELECT COALESCE(SUM(u.total_tokens), 0) FROM usage u WHERE u.session_id = s.id) AS total_tokens
                   FROM sessions s JOIN repos r ON r.id = s.repo_id
                    WHERE r.repo_hash = ?
                    ORDER BY s.updated_at DESC, s.rowid ASC LIMIT ?""",
                (repo_hash, limit),
            ).fetchall()
        return conn.execute(
            """SELECT s.*, r.name AS repo_name, r.root_path AS repo_path,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count,
                       (SELECT COALESCE(SUM(u.total_tokens), 0) FROM usage u WHERE u.session_id = s.id) AS total_tokens
                FROM sessions s JOIN repos r ON r.id = s.repo_id
                ORDER BY s.updated_at DESC, s.rowid ASC LIMIT ?""",
            (limit,),
        ).fetchall()


def delete_session(session_id: str, db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))


# ---------------------------------------------------------------------------
# Messages & usage
# ---------------------------------------------------------------------------

def add_message(
    session_id: str,
    role: str,
    content: str,
    db_path: Path | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, now_iso()),
        )
        conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (now_iso(), session_id))


def list_messages(session_id: str, db_path: Path | None = None) -> list[sqlite3.Row]:
    with connect(db_path) as conn:
        return conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()


def add_usage(
    session_id: str,
    question: str,
    tier: str,
    model: str,
    input_tokens: int,
    output_tokens: int,
    iterations: int = 0,
    duration_ms: int = 0,
    answer_source: str = "",
    db_path: Path | None = None,
) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """INSERT INTO usage (session_id, question, tier, answer_source, model,
                   input_tokens, output_tokens, total_tokens, iterations, duration_ms, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id, question, tier, answer_source, model,
                input_tokens, output_tokens, input_tokens + output_tokens,
                iterations, duration_ms, now_iso(),
            ),
        )


def list_usage(session_id: str, db_path: Path | None = None) -> list[sqlite3.Row]:
    with connect(db_path) as conn:
        return conn.execute(
            "SELECT * FROM usage WHERE session_id = ? ORDER BY id",
            (session_id,),
        ).fetchall()


def list_usage_by_session(db_path: Path | None = None) -> list[sqlite3.Row]:
    with connect(db_path) as conn:
        return conn.execute(
            """SELECT s.id AS session_id, COUNT(u.id) AS queries,
                      COALESCE(SUM(u.input_tokens), 0) AS input_tokens,
                      COALESCE(SUM(u.output_tokens), 0) AS output_tokens,
                      COALESCE(SUM(u.total_tokens), 0) AS total_tokens
               FROM sessions s LEFT JOIN usage u ON u.session_id = s.id
               GROUP BY s.id ORDER BY s.updated_at DESC"""
        ).fetchall()


def usage_totals(session_id: str, db_path: Path | None = None) -> dict:
    with connect(db_path) as conn:
        row = conn.execute(
            """SELECT COUNT(*) AS queries,
                      COALESCE(SUM(input_tokens), 0) AS input_tokens,
                      COALESCE(SUM(output_tokens), 0) AS output_tokens,
                      COALESCE(SUM(total_tokens), 0) AS total_tokens,
                      COALESCE(SUM(duration_ms), 0) AS duration_ms
               FROM usage WHERE session_id = ?""",
            (session_id,),
        ).fetchone()
    return dict(row)
