"""Cross-session RLM persistence via dill serialization.

Saves and restores the REPL namespace (`context_0` with lightweight metadata,
computed variables, history) and the conversation message trajectory so a
session can be resumed across process restarts without extra LLM calls.

Requires the small hooks from `patch_rlm.py` applied to the installed `rlm`
library (`_skip_next_context_add`, `_persisted_root_prompt`).
"""

import base64
import io
import os
import types
from dataclasses import dataclass, field
from typing import Any

import dill


@dataclass
class SessionState:
    repl_namespace: dict[str, Any]
    context_count: int = 0
    history_count: int = 0
    compaction_history: list[Any] = field(default_factory=list)
    message_history: list[dict[str, Any]] = field(default_factory=list)
    root_prompt: str = ""


def build_initial_state(lightweight_data: dict, root_prompt: str = "") -> SessionState:
    """Create the initial REPL state with lightweight metadata in `context_0`."""
    return SessionState(
        repl_namespace={"context_0": lightweight_data, "context": lightweight_data},
        context_count=1,
        history_count=0,
        compaction_history=[],
        message_history=[],
        root_prompt=root_prompt,
    )


class PersistentSession:
    def __init__(self, rlm_instance):
        self.rlm = rlm_instance

    def _get_repl_env(self):
        env = getattr(self.rlm, "_persistent_env", None)
        if env is None:
            raise RuntimeError(
                "No persistent environment found. Call load() or init_env() first."
            )
        return env

    def init_env(self) -> None:
        """Create the REPL environment without making an LM API call."""
        if getattr(self.rlm, "_persistent_env", None) is not None:
            return
        from rlm.environments import get_environment

        env_kwargs = self.rlm.environment_kwargs.copy()
        env_kwargs["depth"] = self.rlm.depth + 1
        if self.rlm.environment_type in ("local", "ipython", "docker") and self.rlm.max_depth > 1:
            env_kwargs["subcall_fn"] = self.rlm._subcall
        if self.rlm.custom_tools is not None:
            env_kwargs["custom_tools"] = self.rlm.custom_tools
        if self.rlm.custom_sub_tools is not None:
            env_kwargs["custom_sub_tools"] = self.rlm.custom_sub_tools
        if self.rlm.compaction and self.rlm.environment_type in ("local", "docker"):
            env_kwargs["compaction"] = True
        env_kwargs["max_concurrent_subcalls"] = self.rlm.max_concurrent_subcalls

        env = get_environment(self.rlm.environment_type, env_kwargs)
        self.rlm._persistent_env = env
        self.rlm._skip_next_context_add = True

    def _get_message_history(self) -> list[dict[str, Any]]:
        env = self._get_repl_env()
        for key in ("history_0", "history"):
            value = env.locals.get(key)
            if isinstance(value, list):
                return list(value)
        return []

    def save_state(self) -> SessionState:
        env = self._get_repl_env()
        repl_locals = dict(env.locals)
        repl_locals.pop("answer", None)

        def _is_picklable(value: Any) -> bool:
            try:
                dill.dumps(value)
                return True
            except Exception:
                return False

        def _keep(value: Any) -> bool:
            if isinstance(value, (io.TextIOBase, io.BufferedIOBase, io.RawIOBase)):
                return False
            if isinstance(value, types.ModuleType):
                return False
            return _is_picklable(value)

        repl_locals = {k: v for k, v in repl_locals.items() if _keep(v)}
        message_history = self._get_message_history()

        return SessionState(
            repl_namespace=repl_locals,
            context_count=env._context_count,
            history_count=env._history_count,
            compaction_history=list(getattr(env, "_compaction_history", [])),
            message_history=message_history,
            root_prompt=(
                getattr(self.rlm, "_persisted_root_prompt", "")
                or env.locals.get("root_prompt", "")
                or ""
            ),
        )

    def load_state(self, state: SessionState) -> None:
        self.init_env()
        env = self._get_repl_env()
        env.locals.update(state.repl_namespace)
        if "context_0" in env.locals:
            env.locals["context"] = env.locals["context_0"]
        if "history_0" in env.locals:
            env.locals["history"] = env.locals["history_0"]
        env._context_count = state.context_count
        env._history_count = state.history_count
        if state.compaction_history and hasattr(env, "_compaction_history"):
            env._compaction_history = list(state.compaction_history)
            env.locals["history"] = env._compaction_history
        if state.message_history:
            env.locals["history_0"] = list(state.message_history)
            env.locals["history"] = env.locals["history_0"]
            env._history_count = max(env._history_count, 1)

        state_root_prompt = getattr(state, "root_prompt", "") or ""
        self.rlm._persisted_root_prompt = state_root_prompt
        if state_root_prompt:
            env.locals["root_prompt"] = state_root_prompt
        self.rlm._skip_next_context_add = True

    def save(self, file_path: str) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(file_path)), exist_ok=True)
        state = self.save_state()
        with open(file_path, "wb") as f:
            dill.dump(state, f)
        return file_path

    def load(self, file_path: str) -> None:
        if not os.path.exists(file_path):
            raise FileNotFoundError(f"No saved session at {file_path}")
        with open(file_path, "rb") as f:
            state = dill.load(f)
        self.load_state(state)

    def save_to_string(self) -> str:
        return base64.b64encode(dill.dumps(self.save_state())).decode("utf-8")

    def load_from_string(self, encoded: str) -> None:
        self.load_state(dill.loads(base64.b64decode(encoded.encode("utf-8"))))
