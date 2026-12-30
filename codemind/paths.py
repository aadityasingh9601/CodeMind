"""XDG base-directory paths for codemind.

All paths are computed from the environment at call time so tests and
`--data-dir` overrides can relocate them without import-time side effects.
"""

import os
from pathlib import Path


def _xdg(var: str, default: str) -> Path:
    value = os.environ.get(var, "").strip()
    if value:
        return Path(value).expanduser()
    return Path.home() / default


def data_dir() -> Path:
    override = os.environ.get("CODEMIND_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_DATA_HOME", ".local/share") / "codemind"


def config_dir() -> Path:
    override = os.environ.get("CODEMIND_CONFIG_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    return _xdg("XDG_CONFIG_HOME", ".config") / "codemind"


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / "codemind"


def db_path() -> Path:
    override = os.environ.get("CODEMIND_DB", "").strip()
    if override:
        p = Path(override).expanduser()
        if p.is_absolute():
            return p
        return data_dir() / p
    return data_dir() / "codemind.db"


def config_file() -> Path:
    return config_dir() / "config.toml"


def indexes_dir() -> Path:
    return data_dir() / "indexes"


def sessions_dir() -> Path:
    return data_dir() / "sessions"


def logs_dir() -> Path:
    return state_dir() / "logs"


def ensure_dirs() -> None:
    for path in (data_dir(), config_dir(), state_dir(), indexes_dir(), sessions_dir(), logs_dir()):
        path.mkdir(parents=True, exist_ok=True)
