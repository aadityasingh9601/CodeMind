"""RLM construction and setup_code embedding for local-repo sessions."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from rlm import RLM

from codemind import config, guardrails, indexer, persistent_session, prompt


def _embed_module_source(path: Path) -> str:
    source = path.read_text(encoding="utf-8")
    marker = 'if __name__ == "__main__":'
    idx = source.find(marker)
    if idx != -1:
        source = source[:idx].rstrip() + "\n"
    return source


def build_setup_code(repo_root: str, ignore_patterns: list[tuple[str, bool, bool]] | None = None) -> str:
    """Build setup_code injected into every LocalREPL environment.

    Order matters:
      1. sys.path + absolute vars (import real indexer before guardrails overlay).
      2. Top up sandbox __builtins__ with benign names needed by definitions.
      3. Embed guardrail definitions + apply in-place __builtins__ overlay.
      4. Embed helper definitions last so their `open` resolves to jailed open.
    """
    package_dir = Path(__file__).resolve().parent
    source_parent = str(package_dir.parent)
    patterns = ignore_patterns if ignore_patterns is not None else indexer.load_ignore_rules(repo_root).serialized_patterns()

    boot = (
        f"# {guardrails.SETUP_CODE_SENTINEL}\n"
        "import sys as _host_sys\n"
        "import builtins as _real_builtins\n"
        f"_host_sys.path.insert(0, {source_parent!r})\n"
        f"_CODEBASE_ROOT = {os.path.realpath(repo_root)!r}\n"
        f"_IGNORE_PATTERNS = {patterns!r}\n"
        "_LRI = None\n"
        "import codemind.indexer as _lri_mod\n"
        "_LRI = _lri_mod\n"
    )
    topup = (
        "_need_topup = ('frozenset', 'bytes', 'bytearray', 'memoryview', "
        "'complex', 'staticmethod', 'classmethod', 'super')\n"
        "for _n in _need_topup:\n"
        "    if _n not in __builtins__:\n"
        "        __builtins__[_n] = getattr(_real_builtins, _n)\n"
    )
    return (
        boot
        + topup
        + _embed_module_source(Path(guardrails.__file__))
        + "_apply_repl_guardrails(__builtins__, _CODEBASE_ROOT, _IGNORE_PATTERNS)\n"
        + _embed_module_source(Path(persistent_session.__file__).parent / "codebase_helpers.py")
        + "\n"
    )


def create_rlm(
    cfg: config.Config,
    repo_root: str,
    api_key: str,
    ignore_patterns: list[tuple[str, bool, bool]] | None = None,
) -> RLM:
    backend = config.provider_backend(cfg.provider)
    return RLM(
        backend=backend,
        backend_kwargs={"model_name": cfg.model, "api_key": api_key},
        environment="local",
        environment_kwargs={"setup_code": build_setup_code(repo_root, ignore_patterns)},
        max_depth=2,
        max_iterations=cfg.max_iterations,
        max_errors=cfg.max_errors,
        max_timeout=cfg.max_timeout,
        max_tokens=cfg.max_tokens,
        max_budget=cfg.max_budget,
        sampling_args={"temperature": cfg.temperature},
        custom_system_prompt=prompt.SYSTEM_PROMPT_CODEBASE,
        orchestrator=False,
        verbose=cfg.verbose,
        persistent=True,
    )


def init_session_state(
    rlm: RLM,
    lightweight_data: dict,
    state_path: str,
) -> str:
    """Seed a fresh REPL session with lightweight metadata, no LLM call."""
    session = persistent_session.PersistentSession(rlm)
    session.load_state(persistent_session.build_initial_state(lightweight_data, prompt.ROOT_PROMPT))
    return session.save(state_path)


def resume_session_state(rlm: RLM, state_path: str) -> None:
    persistent_session.PersistentSession(rlm).load(state_path)


def save_session_state(rlm: RLM, state_path: str) -> str:
    return persistent_session.PersistentSession(rlm).save(state_path)


def update_context(rlm: RLM, lightweight_data: dict) -> None:
    env = getattr(rlm, "_persistent_env", None)
    if env is None:
        return
    env.locals["context_0"] = lightweight_data
    env.locals["context"] = lightweight_data


def usage_from_result(result: Any) -> dict[str, int]:
    summary = getattr(result, "usage_summary", None)
    metadata = getattr(result, "metadata", None) or {}
    iterations = len(metadata.get("iterations", [])) if isinstance(metadata, dict) else 0
    return {
        "input_tokens": int(getattr(summary, "total_input_tokens", 0) or 0),
        "output_tokens": int(getattr(summary, "total_output_tokens", 0) or 0),
        "iterations": iterations,
    }
