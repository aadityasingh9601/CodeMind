"""On-demand file helpers injected into the RLM REPL namespace.

Injected via `setup_code` on every fresh and restored session. Local-only:
all reads go through `indexer`'s guarded readers against the detected repo
root (root containment, sensitive-file denies, .codemindignore, size caps).
"""

try:
    _CODEBASE_ROOT
except NameError:
    _CODEBASE_ROOT = ""

try:
    _LRI
except NameError:
    _LRI = None


def load_codebase_metadata() -> dict:
    """Return the lightweight metadata dict already loaded in `context`."""
    try:
        return context
    except NameError:
        return {"error": "no codebase context loaded"}


def get_file_content(path: str) -> str:
    """Read one repo-relative file (guarded, read-only)."""
    if _LRI is None:
        return "[BLOCKED: local index reader unavailable]"
    try:
        return _LRI.read_local_file(_CODEBASE_ROOT, path)
    except Exception as e:
        return f"Error reading file: {e}"


def get_multiple_files(paths: list) -> dict:
    """Read multiple repo-relative files; returns {path: content}."""
    if _LRI is None:
        return {p: "[BLOCKED: local index reader unavailable]" for p in paths}
    try:
        return _LRI.get_multiple_files_local(_CODEBASE_ROOT, paths)
    except Exception as e:
        return {p: f"Error: {e}" for p in paths}


def search_files_by_keyword(keyword: str) -> list:
    """Search repo file contents for a keyword; returns matching paths."""
    if _LRI is None:
        return ["[BLOCKED: local index reader unavailable]"]
    try:
        return _LRI.search_local_files(_CODEBASE_ROOT, keyword)
    except Exception as e:
        return [f"Search error: {e}"]
