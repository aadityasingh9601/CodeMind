"""Hardened REPL guardrails for the sandboxed LocalREPL namespace.

Injected as SOURCE into the RLM's setup_code; `_apply_repl_guardrails`
mutates the sandbox __builtins__ dict in place. Everything below the
docstring is definition-only so it is safe to exec-embed (no side effects,
no `__main__` block).

Layers:
  1. jailed_open — read-only open limited to the repo root and REPL temp dir;
     built-in sensitive paths + `.codemindignore` patterns blocked.
  2. allowlist __import__ — curated stdlib only; `os` is a read-only proxy.
  3. eval/exec/compile/input/globals/locals stay None; setattr/delattr removed.
  4. safe `os` proxy omits mutating/process attributes and filters secret env.

Importable standalone for unit testing.
"""

import ast as _ast
import builtins as _builtins
import os as _os
import re as _re
import types as _types

_PermissionError = _builtins.PermissionError
_ImportError = _builtins.ImportError

SETUP_CODE_SENTINEL = "_CODEMIND_SETUP_CODE"

_ALLOWED_IMPORT_MODULES = frozenset({
    "json", "re", "os", "collections", "itertools", "functools",
    "math", "ast", "typing", "dataclasses", "string", "random", "statistics",
    "datetime", "time", "uuid", "copy", "operator", "difflib", "textwrap",
    "enum", "hashlib", "base64", "heapq", "bisect", "decimal",
    "fractions", "pprint", "unicodedata", "binascii", "struct", "zlib",
})

_FORBIDDEN_NAME_IDS = frozenset({
    "__builtins__", "_real_builtins", "_host_sys", "_LRI", "_lri_mod",
    "_CODEBASE_ROOT", "_IGNORE_PATTERNS", "_SAFE_OS_PROXY",
    "_apply_repl_guardrails", "make_jailed_open", "make_allowlist_import",
    "_build_safe_os", "validate_repl_code",
})

_FORBIDDEN_CALL_NAMES = frozenset({
    "eval", "exec", "compile", "input", "globals", "locals",
    "setattr", "delattr", "__import__", "vars",
})

_FORBIDDEN_ATTR_NAMES = frozenset({
    "__class__", "__bases__", "__mro__", "__subclasses__", "__globals__",
    "__code__", "__builtins__", "__reduce__", "__reduce_ex__", "__getattribute__",
    "__dict__", "__loader__", "__spec__", "__init_subclass__", "__bytes__",
    "func_globals", "func_code", "f_globals", "f_builtins", "f_locals",
    "gi_frame", "cr_frame", "ag_frame", "tb_frame",
})

_FORBIDDEN_CALL_ATTRS = _FORBIDDEN_ATTR_NAMES | frozenset({
    "system", "popen", "posix_spawn", "spawnv", "spawnve", "spawnvp",
    "spawnl", "spawnle", "spawnlp", "spawnlpe", "execl", "execle", "execlp",
    "execv", "execve", "execvp", "execvpe", "fork", "forkpty", "kill",
    "killpg", "chdir", "fchdir", "chmod", "chown", "remove", "unlink",
    "rmdir", "mkdir", "makedirs", "rename", "replace", "symlink", "link",
    "putenv", "unsetenv", "write", "writelines", "write_text", "write_bytes",
})

_OS_BLOCKED_ATTRS = frozenset({
    "system", "popen", "posix_spawn", "spawnv", "spawnve", "spawnvp",
    "spawnl", "spawnle", "spawnlp", "spawnlpe", "execl", "execle", "execlp",
    "execv", "execve", "execvp", "execvpe", "fork", "forkpty",
    "kill", "killpg", "nice", "chdir", "fchdir", "chmod", "chown", "lchmod",
    "lchown", "fchmod", "fchown", "umask", "chroot", "makedev",
    "remove", "removedirs", "unlink", "rmdir", "mkdir", "makedirs", "mkfifo",
    "mknod", "rename", "renames", "replace", "link", "symlink", "readlink",
    "truncate", "utime", "setxattr", "removexattr", "getxattr", "listxattr",
    "open", "close", "fdopen", "dup", "dup2", "pipe", "write", "sendfile",
    "setuid", "seteuid", "setreuid", "setgid", "setegid", "setregid",
    "setgroups", "initgroups", "setpriority", "setrlimit", "prlimit",
    "setpgid", "setpgrp", "setsid", "setns", "startfile", "closerange",
    "environ", "putenv", "unsetenv", "getenv",
})

_SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "PASS",
                     "CREDENTIAL", "AUTH", "PRIVATE")

_JAIL_SENSITIVE_DIRS = frozenset({
    ".git", ".hg", ".svn", ".next", "node_modules", "venv", ".venv",
    "__pycache__", ".ssh", ".pytest_cache", ".mypy_cache", ".terraform",
    ".idea", ".vscode", "dist", "build", "site-packages", ".codemind",
})
_JAIL_SENSITIVE_EXTENSIONS = (
    ".pem", ".key", ".p12", ".pfx", ".p8", ".jks", ".p7b", ".crt", ".cer",
    ".env", ".lock", ".sql",
)


def _is_secret_env_key(name: str) -> bool:
    upper = str(name).upper()
    return any(h in upper for h in _SECRET_ENV_HINTS)


def _build_safe_os() -> _types.ModuleType:
    proxy = _types.ModuleType("os")
    for attr in dir(_os):
        if attr in _OS_BLOCKED_ATTRS or attr == "path" or attr.startswith("__"):
            continue
        try:
            setattr(proxy, attr, getattr(_os, attr))
        except Exception:
            pass
    proxy.environ = {
        k: v for k, v in _os.environ.items() if not _is_secret_env_key(k)
    }
    return proxy


_SAFE_OS_PROXY = _build_safe_os()


def _is_sensitive_relpath(rel: str, ignore_patterns=()) -> bool:
    comps = [c for c in rel.split("/") if c]
    if any(c in _JAIL_SENSITIVE_DIRS for c in comps):
        return True
    if any(sub in rel for sub in (".env", ".lock")):
        return True
    lower = rel.lower()
    if lower.endswith(_JAIL_SENSITIVE_EXTENSIONS):
        return True
    ignored = False
    for pattern, negated, _dir_only in ignore_patterns:
        if _re.match(pattern, rel.lstrip("/")):
            ignored = not negated
    return ignored


def make_jailed_open(allowed_roots: tuple[str, ...], ignore_patterns=(), real_open=open):
    def jailed_open(file, mode="r", *args, **kwargs):
        if isinstance(file, int):
            raise _PermissionError("[GUARDRAIL] file descriptor open blocked")
        if isinstance(mode, str) and any(ch in mode for ch in "wax+"):
            raise _PermissionError(
                f"[GUARDRAIL] write mode blocked: open({file!r}, {mode!r})"
            )
        try:
            path = _os.fsdecode(file)
        except Exception:
            path = str(file)

        resolved = _os.path.realpath(path)
        roots = tuple(_os.path.realpath(r) for r in allowed_roots)
        inside = False
        for root in roots:
            if resolved == root or resolved.startswith(root + _os.sep):
                inside = True
                rel = _os.path.relpath(resolved, root).replace(_os.sep, "/")
                if _is_sensitive_relpath(rel, ignore_patterns):
                    raise _PermissionError(
                        f"[GUARDRAIL] sensitive path blocked: {path}"
                    )
                break
        if not inside:
            raise _PermissionError(f"[GUARDRAIL] path outside allowed roots: {path}")
        return real_open(file, mode, *args, **kwargs)

    return jailed_open


def make_allowlist_import(real_import=__import__):
    def allowlist_import(name, globals_=None, locals_=None, fromlist=(), level=0):
        if level not in (0, -1):
            raise _ImportError(f"[GUARDRAIL] relative import blocked: {name!r}")
        base = name.split(".")[0]
        if base not in _ALLOWED_IMPORT_MODULES:
            raise _ImportError(f"[GUARDRAIL] import blocked: {name!r}")
        module = real_import(name, globals_, locals_, fromlist, level)
        if base == "os":
            module = _SAFE_OS_PROXY
        return module

    return allowlist_import


def _make_guarded_getattr(real_getattr=_builtins.getattr):
    def guarded_getattr(obj, name, *args, **kwargs):
        if isinstance(name, str):
            if name in _FORBIDDEN_ATTR_NAMES or (
                name.startswith("__") and name.endswith("__")
            ):
                raise _PermissionError(f"[GUARDRAIL] attribute blocked: {name}")
        return real_getattr(obj, name, *args, **kwargs)

    return guarded_getattr


def validate_repl_code(code: str) -> None:
    if SETUP_CODE_SENTINEL in code:
        return
    try:
        tree = _ast.parse(code)
    except SyntaxError:
        return
    for node in _ast.walk(tree):
        if isinstance(node, _ast.Name) and node.id in _FORBIDDEN_NAME_IDS:
            raise _PermissionError(f"[GUARDRAIL] name blocked: {node.id}")
        elif isinstance(node, _ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in _ALLOWED_IMPORT_MODULES:
                    raise _PermissionError(f"[GUARDRAIL] import blocked: {alias.name}")
        elif isinstance(node, _ast.ImportFrom):
            if node.level not in (0, None):
                raise _PermissionError(f"[GUARDRAIL] relative import blocked: {node.module!r}")
            base = (node.module or "").split(".")[0]
            if base not in _ALLOWED_IMPORT_MODULES:
                raise _PermissionError(f"[GUARDRAIL] import blocked: {node.module!r}")
        elif isinstance(node, _ast.Attribute):
            if node.attr in _FORBIDDEN_ATTR_NAMES or (
                node.attr.startswith("__") and node.attr.endswith("__")
            ):
                raise _PermissionError(f"[GUARDRAIL] attribute blocked: {node.attr}")
        elif isinstance(node, _ast.Call):
            func = node.func
            if isinstance(func, _ast.Name) and func.id in _FORBIDDEN_CALL_NAMES:
                raise _PermissionError(f"[GUARDRAIL] call blocked: {func.id}")
            if isinstance(func, _ast.Attribute) and func.attr in _FORBIDDEN_CALL_ATTRS:
                raise _PermissionError(f"[GUARDRAIL] call blocked: {func.attr}")
            if isinstance(func, _ast.Name) and func.id == "getattr" and len(node.args) >= 2:
                arg = node.args[1]
                if isinstance(arg, _ast.Constant) and isinstance(arg.value, str):
                    if arg.value in _FORBIDDEN_ATTR_NAMES or (
                        arg.value.startswith("__") and arg.value.endswith("__")
                    ):
                        raise _PermissionError(f"[GUARDRAIL] attribute blocked: {arg.value}")
            if isinstance(func, _ast.Name) and func.id == "open":
                mode_arg = node.args[1] if len(node.args) >= 2 else None
                for kw in node.keywords:
                    if kw.arg == "mode":
                        mode_arg = kw.value
                if isinstance(mode_arg, _ast.Constant) and isinstance(mode_arg.value, str):
                    if any(ch in mode_arg.value for ch in "wax+"):
                        raise _PermissionError(f"[GUARDRAIL] write mode blocked: open(..., {mode_arg.value!r})")


def _apply_repl_guardrails(builtins_dict: dict, repo_root: str, ignore_patterns=()) -> None:
    if not isinstance(builtins_dict, dict):
        raise RuntimeError("[GUARDRAIL] __builtins__ is not a dict; refusing to patch")

    real_open = builtins_dict.get("open", open)
    real_import = builtins_dict.get("__import__", __import__)
    cwd = _os.getcwd()

    allowed_roots = (
        _os.path.realpath(repo_root) if repo_root else _os.path.realpath(cwd),
    )
    builtins_dict["open"] = make_jailed_open(
        allowed_roots, ignore_patterns=ignore_patterns, real_open=real_open
    )
    builtins_dict["__import__"] = make_allowlist_import(real_import=real_import)
    builtins_dict["getattr"] = _make_guarded_getattr(
        builtins_dict.get("getattr", _builtins.getattr)
    )

    for name in ("setattr", "delattr"):
        builtins_dict.pop(name, None)
    for name in ("eval", "exec", "compile", "input", "globals", "locals", "vars"):
        if builtins_dict.get(name) is not None:
            builtins_dict[name] = None
