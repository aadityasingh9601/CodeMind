"""Local repository lightweight indexer + guarded file readers.

Produces the same lightweight JSON shape used by the RLM context:
  {repo_name, description, file_tree, files_metadata}
No full file contents are ever written to disk.

Built-in security denies (secrets, private keys, generated dirs, binary/data
extensions) always apply and cannot be overridden by `.codemindignore`.
`.codemindignore` adds extra gitignore-style excludes on top.
"""

from __future__ import annotations

import ast
import json
import os
import re
import sys
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
# Built-in deny lists (security baseline — never overridable)
# ---------------------------------------------------------------------------

SKIP_DIR_COMPONENTS = frozenset({
    "node_modules", ".git", ".hg", ".svn", ".next", "venv", ".venv",
    "env", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".terraform", ".ssh", ".idea", ".vscode", "dist", "build", "out",
    "target", "vendor", "site-packages", ".codemind",
})

SKIP_SUBSTRINGS = (".env", ".lock")

SKIP_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".svg", ".webp", ".avif",
    ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp4", ".mp3", ".mov",
    ".webm", ".wav", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz",
    ".sql",
)

SECRET_EXTENSIONS = (
    ".pem", ".key", ".p12", ".pfx", ".p8", ".jks", ".p7b", ".crt", ".cer",
)

DATA_EXTENSIONS = (
    ".db", ".sqlite", ".sqlite3", ".pyc", ".pyo", ".class", ".o", ".a",
    ".so", ".dll", ".dylib", ".exe", ".bin", ".wasm", ".pdf", ".dill",
)

MAX_TEXT_BYTES = 5_000_000
READ_CAP_BYTES = 2_000_000
SEARCH_CAP_BYTES = 2_000_000
SEARCH_MAX_RESULTS = 200

BLOCKED_PREFIX = "[BLOCKED"
IGNORE_FILE = ".codemindignore"

LANGUAGE_EXTENSIONS = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "tsx", ".jsx": "jsx", ".md": "markdown",
    ".mdx": "markdown", ".json": "json", ".yml": "yaml", ".yaml": "yaml",
    ".css": "css", ".scss": "scss", ".html": "html", ".sql": "sql",
    ".sh": "bash", ".go": "go", ".rs": "rust", ".java": "java", ".rb": "ruby",
    ".php": "php", ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
    ".cs": "csharp", ".kt": "kotlin", ".tf": "hcl", ".toml": "toml",
    ".ini": "ini", ".txt": "text", ".csv": "text", ".env": "dotenv",
    ".dockerfile": "dockerfile",
}


def builtin_skip_reason(path: str) -> str | None:
    norm = path.replace("\\", "/")
    components = [c for c in norm.split("/") if c]
    for c in components:
        if c in SKIP_DIR_COMPONENTS:
            return f"skip dir: {c}"
    for sub in SKIP_SUBSTRINGS:
        if sub in norm:
            return f"skip substring: {sub}"
    lower = norm.lower()
    if lower.endswith(".sql"):
        return "skip extension: .sql"
    leaf = components[-1].lower() if components else ""
    if leaf == IGNORE_FILE.lower():
        return "skip tool config"
    for ext in SKIP_EXTENSIONS + SECRET_EXTENSIONS + DATA_EXTENSIONS:
        if leaf.endswith(ext):
            return f"skip extension: {ext}"
    return None


def should_skip(path: str) -> bool:
    """Built-in deny check only (no .codemindignore)."""
    return builtin_skip_reason(path) is not None


def skip_reason(path: str) -> str | None:
    return builtin_skip_reason(path)


# ---------------------------------------------------------------------------
# .codemindignore (gitignore-style, stdlib only)
# ---------------------------------------------------------------------------

def _glob_to_regex(pattern: str) -> str:
    out: list[str] = []
    i = 0
    n = len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                i += 2
                if i < n and pattern[i] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
            else:
                out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            if j < n and pattern[j] in ("!", "^"):
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j < n:
                chunk = pattern[i + 1:j].replace("\\", "\\\\")
                if chunk.startswith("!"):
                    chunk = "^" + chunk[1:]
                out.append("[" + chunk + "]")
                i = j + 1
                continue
            out.append(r"\[")
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def compile_ignore_pattern(line: str) -> tuple[str, bool, bool] | None:
    """Return (regex, negated, dir_only) or None for blank/comment lines."""
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    negated = line.startswith("!")
    if negated:
        line = line[1:].strip()
        if not line:
            return None
    line = line.replace("\\", "/")
    dir_only = line.endswith("/")
    anchored = line.startswith("/") or "/" in line.rstrip("/")
    body = _glob_to_regex(line.strip("/"))
    prefix = "^" if anchored else r"^(?:.*/)?"
    regex = prefix + body + r"(?:/.*)?$"
    return regex, negated, dir_only


def load_ignore_rules(repo_root: str, ignore_file: str = IGNORE_FILE) -> "IgnoreRules":
    rules: list[tuple[re.Pattern, bool, bool]] = []
    path = os.path.join(repo_root, ignore_file)
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                compiled = compile_ignore_pattern(line)
                if compiled is None:
                    continue
                regex, negated, dir_only = compiled
                rules.append((re.compile(regex), negated, dir_only))
    except (OSError, UnicodeDecodeError):
        pass
    return IgnoreRules(rules)


@dataclass
class IgnoreRules:
    rules: list[tuple[re.Pattern, bool, bool]] = field(default_factory=list)

    def custom_reason(self, path: str) -> str | None:
        norm = path.replace("\\", "/").lstrip("/")
        ignored = False
        for regex, negated, _dir_only in self.rules:
            if regex.match(norm):
                ignored = not negated
        return f"ignored by {IGNORE_FILE}" if ignored else None

    def skip_reason(self, path: str) -> str | None:
        return builtin_skip_reason(path) or self.custom_reason(path)

    def should_skip(self, path: str) -> bool:
        return self.skip_reason(path) is not None

    def serialized_patterns(self) -> list[tuple[str, bool, bool]]:
        return [(p.pattern, negated, dir_only) for p, negated, dir_only in self.rules]


def get_file_language(path: str) -> str:
    lower = path.lower()
    if lower.endswith("dockerfile"):
        return "dockerfile"
    for ext, lang in LANGUAGE_EXTENSIONS.items():
        if lower.endswith(ext):
            return lang
    return "text"


def extract_imports_python(content: str) -> list[str]:
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError):
        return []
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(n.name for n in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return imports


def extract_imports_js(content: str) -> list[str]:
    patterns = [
        r"import\s+.*?\s+from\s+['\"](.+?)['\"]",
        r"require\(['\"](.+?)['\"]\)",
    ]
    imports: list[str] = []
    for pattern in patterns:
        imports.extend(re.findall(pattern, content))
    return imports


def _read_text(path: str, cap: int = MAX_TEXT_BYTES) -> tuple[str | None, bool]:
    try:
        if os.path.getsize(path) > cap:
            with open(path, "rb") as f:
                raw = f.read(cap)
            try:
                return raw.decode("utf-8", errors="strict"), True
            except UnicodeDecodeError:
                return None, False
        with open(path, "rb") as f:
            raw = f.read()
        try:
            return raw.decode("utf-8"), False
        except UnicodeDecodeError:
            return None, False
    except OSError:
        return None, False


def _count_lines(path: str) -> int:
    count = 0
    try:
        with open(path, "rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                count += chunk.count(b"\n")
    except OSError:
        return 0
    return count


def _readme_description(repo_root: str) -> str:
    for name in ("README.md", "README.rst", "README"):
        candidate = os.path.join(repo_root, name)
        if not os.path.isfile(candidate):
            continue
        text, _ = _read_text(candidate, cap=64_000)
        if not text:
            continue
        for para in re.split(r"\n\s*\n", text):
            lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
            if lines and lines[0].startswith("#"):
                lines = lines[1:]
            if lines:
                return " ".join(lines)[:200].strip()
    return ""


def _realpath_relative(repo_root: str, path: str) -> str | None:
    """Resolve `path` against `repo_root`; None if it escapes the root."""
    base = os.path.realpath(repo_root)
    candidate = os.path.realpath(os.path.join(base, path.lstrip("/\\")))
    if candidate == base or candidate.startswith(base + os.sep):
        return candidate
    return None


# ---------------------------------------------------------------------------
# Index builder
# ---------------------------------------------------------------------------

def build_lightweight_index(
    repo_root: str,
    repo_name: str | None = None,
    description: str | None = None,
    rules: IgnoreRules | None = None,
) -> dict:
    """Build the lightweight codebase metadata JSON for a local repo."""
    root = os.path.realpath(repo_root)
    if not os.path.isdir(root):
        raise NotADirectoryError(f"Not a directory: {repo_root}")

    rules = rules or load_ignore_rules(root)
    resolved_name = repo_name or os.path.basename(root) or root
    resolved_desc = description if description is not None else _readme_description(root)

    file_tree: list[str] = []
    files_metadata: dict[str, dict] = {}

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = os.path.relpath(dirpath, root)
        rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")

        kept_dirs = []
        for d in dirnames:
            rel_dir_path = f"{rel_dir}/{d}".strip("/") if rel_dir else d
            if rules.should_skip(rel_dir_path):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fname in filenames:
            rel_path = f"{rel_dir}/{fname}".strip("/") if rel_dir else fname
            if rules.should_skip(rel_path):
                continue
            abs_path = os.path.join(dirpath, fname)
            if os.path.islink(abs_path):
                continue

            language = get_file_language(rel_path)
            size_lines = _count_lines(abs_path)
            imports: list[str] = []

            if language in ("python", "javascript", "typescript", "tsx", "jsx"):
                content, _ = _read_text(abs_path, cap=MAX_TEXT_BYTES)
                if content is not None:
                    imports = (
                        extract_imports_python(content)
                        if language == "python"
                        else extract_imports_js(content)
                    )
                else:
                    language = "binary"

            file_tree.append(rel_path)
            files_metadata[rel_path] = {
                "language": language,
                "size_lines": size_lines,
                "imports": imports,
            }

    file_tree.sort()
    return {
        "repo_name": resolved_name,
        "description": resolved_desc,
        "file_tree": file_tree,
        "files_metadata": {p: files_metadata[p] for p in file_tree},
    }


# ---------------------------------------------------------------------------
# Guarded readers (always enforce built-in denies, .codemindignore, containment)
# ---------------------------------------------------------------------------

def read_local_file(repo_root: str, path: str) -> str:
    root = os.path.realpath(repo_root)
    rel_path = path.replace("\\", "/")
    if rel_path.startswith("/") or ".." in rel_path.split("/"):
        return f"{BLOCKED_PREFIX}: path outside repo root: {path}"

    rules = load_ignore_rules(root)
    reason = rules.skip_reason(rel_path)
    if reason:
        return f"{BLOCKED_PREFIX}: skipped ({reason}): {path}"

    abs_path = _realpath_relative(root, path)
    if abs_path is None:
        return f"{BLOCKED_PREFIX}: path outside repo root: {path}"
    resolved_rel = os.path.relpath(abs_path, root).replace(os.sep, "/")
    resolved_reason = rules.skip_reason(resolved_rel)
    if resolved_reason:
        return f"{BLOCKED_PREFIX}: skipped ({resolved_reason}): {path}"
    if not os.path.exists(abs_path):
        return f"File not found: {path}"
    if os.path.isdir(abs_path):
        return f"{BLOCKED_PREFIX}: is a directory (use file_tree to list files): {path}"

    content, truncated = _read_text(abs_path, cap=READ_CAP_BYTES)
    if content is None:
        return f"{BLOCKED_PREFIX}: binary file, not readable: {path}"
    if truncated:
        content += f"\n[TRUNCATED: file larger than {READ_CAP_BYTES} bytes; showing first {READ_CAP_BYTES} bytes]"
    return content


def get_multiple_files_local(repo_root: str, paths: list[str]) -> dict[str, str]:
    return {p: read_local_file(repo_root, p) for p in paths}


def search_local_files(
    repo_root: str,
    keyword: str,
    max_results: int = SEARCH_MAX_RESULTS,
) -> list[str]:
    root = os.path.realpath(repo_root)
    if not keyword:
        return ["[Search error: empty keyword]"]
    rules = load_ignore_rules(root)
    needle = keyword.lower()
    matches: list[str] = []
    try:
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
                rel_path = f"{rel_dir}/{fname}".strip("/") if rel_dir else fname
                if rules.should_skip(rel_path):
                    continue
                abs_path = os.path.join(dirpath, fname)
                if os.path.islink(abs_path):
                    continue
                content, _ = _read_text(abs_path, cap=SEARCH_CAP_BYTES)
                if content is not None and needle in content.lower():
                    matches.append(rel_path)
                    if len(matches) >= max_results:
                        return matches
    except OSError as e:
        return [f"[Search error: {e}]"]
    return matches


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Build codebase_lightweight.json for a local repo.")
    parser.add_argument("path", nargs="?", help="Path to local repo (default: detect from cwd).")
    parser.add_argument("--output", help="Output path (default: codemind cache location).")
    parser.add_argument("--report", action="store_true", help="Print a scan summary.")
    args = parser.parse_args(argv)

    from codemind import repo as repo_mod

    root = repo_mod.resolve_repo_root(args.path)
    out = args.output or str(repo_mod.index_path_for(root))
    index = build_lightweight_index(root)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2)
    print(f"Built lightweight index -> {out} ({len(index['file_tree'])} files)")
    if args.report:
        print(f"repo: {index['repo_name']} | desc: {index['description'][:80]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
