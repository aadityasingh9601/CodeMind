"""Session lifecycle: bootstrap, resume, ask, and persist chat + usage."""

from __future__ import annotations

import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

from codemind import config, db, paths, repo as repo_mod, rlm_engine, router
from codemind import indexer


@dataclass
class Workspace:
    repo: repo_mod.RepoInfo
    index: dict
    cfg: config.Config
    api_key: str
    rlm: object
    session_id: str
    state_path: Path
    router_ctx: router.RouterContext


def new_session_id() -> str:
    return "ses_" + uuid.uuid4().hex[:12]


def default_session_title(repo_name: str) -> str:
    return f"{repo_name} — {db.now_iso()[:16]}"


def title_from_question(question: str, max_len: int = 60) -> str:
    text = " ".join(question.split())
    if len(text) > max_len:
        text = text[:max_len].rstrip() + "..."
    return text or "Untitled session"


def _state_path(session_id: str) -> Path:
    return paths.sessions_dir() / session_id / "env.dill"


def bootstrap(
    repo_root: str,
    cfg: config.Config,
    api_key: str,
    force_reindex: bool = False,
    session_id: str | None = None,
    db_path: Path | None = None,
) -> Workspace:
    if not api_key:
        raise RuntimeError(
            "No API key configured. Start codemind and use /connect to set a provider, model, and API key."
        )
    paths.ensure_dirs()
    db.init_db(db_path)
    info = repo_mod.ensure_index(repo_root, force=force_reindex, db_path=db_path)
    index = repo_mod.load_index(info.index_path)
    ignore_patterns = indexer.load_ignore_rules(info.root).serialized_patterns()

    rlm = rlm_engine.create_rlm(cfg, info.root, api_key, ignore_patterns)

    if session_id:
        row = db.get_session(session_id, db_path=db_path)
        if row is None:
            rlm.close()
            raise LookupError(f"Session not found: {session_id}")
        if row["repo_id"] != "repo_" + info.repo_hash:
            rlm.close()
            raise ValueError(
                f"Session {session_id} belongs to another repository ({row['repo_id']})."
            )
        state_path = Path(row["dill_path"])
        if not state_path.is_file():
            rlm.close()
            raise FileNotFoundError(f"Session state missing: {state_path}")
        rlm_engine.resume_session_state(rlm, str(state_path))
        rlm_engine.update_context(rlm, index)
    else:
        session_id = new_session_id()
        state_path = _state_path(session_id)
        rlm_engine.init_session_state(rlm, index, str(state_path))
        title = default_session_title(info.name)
        db.create_session(
            session_id=session_id,
            repo_id="repo_" + info.repo_hash,
            title=title,
            model=cfg.model,
            dill_path=str(state_path),
            db_path=db_path,
        )

    ctx = router.RouterContext(
        repo_root=info.root,
        light_index=index,
        cfg=cfg,
        api_key=api_key,
        rlm=rlm,
    )
    return Workspace(
        repo=info,
        index=index,
        cfg=cfg,
        api_key=api_key,
        rlm=rlm,
        session_id=session_id,
        state_path=_state_path(session_id),
        router_ctx=ctx,
    )


def ask(ws: Workspace, question: str, db_path: Path | None = None) -> router.RouterResult:
    totals = db.usage_totals(ws.session_id, db_path=db_path)
    if totals["queries"] >= ws.cfg.max_session_queries:
        raise RuntimeError(
            f"Session query limit reached ({ws.cfg.max_session_queries}). Start a new session with /new."
        )

    info = repo_mod.ensure_index(ws.repo.root, force=False, db_path=db_path)
    if info.built:
        refresh_index(ws, force=False, db_path=db_path, info=info)

    result = router.route_and_answer(ws.router_ctx, question)
    answer_text = result.answer if result.answer is not None else f"[Error] {result.error or 'no answer'}"

    if not db.list_messages(ws.session_id, db_path=db_path):
        row = db.get_session(ws.session_id, db_path=db_path)
        if row and row["title"].startswith(f"{ws.repo.name} — "):
            db.rename_session(ws.session_id, title_from_question(question), db_path=db_path)
    db.add_message(ws.session_id, "user", question, db_path=db_path)
    db.add_message(ws.session_id, "assistant", answer_text, db_path=db_path)
    db.add_usage(
        session_id=ws.session_id,
        question=question,
        tier=result.tier,
        model=ws.cfg.model,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        iterations=result.rlm_iterations,
        duration_ms=int(result.elapsed_seconds * 1000),
        answer_source=result.answer_source,
        db_path=db_path,
    )
    rlm_engine.save_session_state(ws.rlm, str(ws.state_path))
    db.touch_session(ws.session_id, db_path=db_path)
    return result


def rebuild_for_model(ws: Workspace, cfg: config.Config) -> None:
    ignore_patterns = indexer.load_ignore_rules(ws.repo.root).serialized_patterns()
    rlm = rlm_engine.create_rlm(cfg, ws.repo.root, ws.api_key, ignore_patterns)
    try:
        rlm_engine.resume_session_state(rlm, str(ws.state_path))
        rlm_engine.update_context(rlm, ws.index)
    except Exception:
        rlm.close()
        raise
    close(ws)
    ws.cfg = cfg
    ws.rlm = rlm
    ws.router_ctx.cfg = cfg
    ws.router_ctx.rlm = rlm


def refresh_index(
    ws: Workspace,
    force: bool = True,
    db_path: Path | None = None,
    info: repo_mod.RepoInfo | None = None,
) -> bool:
    info = info or repo_mod.ensure_index(ws.repo.root, force=force, db_path=db_path)
    index = repo_mod.load_index(info.index_path)
    changed = info.built or index != ws.index
    ws.repo = info
    ws.index = index
    ws.router_ctx.light_index = index
    rlm_engine.update_context(ws.rlm, index)
    rlm_engine.save_session_state(ws.rlm, str(ws.state_path))
    return changed


def close(ws: Workspace) -> None:
    try:
        ws.rlm.close()
    except Exception:
        pass


def delete_session(session_id: str, db_path: Path | None = None) -> bool:
    row = db.get_session(session_id, db_path=db_path)
    if row is None:
        return False
    db.delete_session(session_id, db_path=db_path)
    state_dir = Path(row["dill_path"]).parent
    if state_dir.is_dir() and state_dir.parent == paths.sessions_dir():
        shutil.rmtree(state_dir, ignore_errors=True)
    return True
