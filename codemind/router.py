"""Query router: META / DIRECT / RLM tiers for local-repository Q&A.

META: answered from codebase_lightweight.json alone (no file reads).
DIRECT: gauge LLM reads only needed files on demand via guarded local readers.
RLM: escalates to the recursive REPL engine for broad / multi-step questions.
"""

from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass, field
from typing import Optional

from rlm import RLM
from rlm.clients import get_client

from codemind import indexer
from codemind import rlm_engine
from codemind.config import Config

GAUGE_MAX_OUTPUT_TOKENS = 4096
DIRECT_BUDGET_CHARS = 60_000
GAUGE_ROUNDS = 2
EVIDENCE_FILES_PER_ROUND = 4
SNIPPET_LIMIT_CHARS = 8_000
SNIPPET_TAIL_CHARS = 4_000
MAX_INDEX_CHARS = 30_000
SHORT_QUESTION_CHARS = 20
LONG_QUESTION_CHARS = 300

META_PATTERNS = [
    r"\b(how many|how much|count|total number of|number of)\b",
    r"\b(list|what are|which)\b.*\b(files|directories|folders|modules|packages|languages|dependencies)\b",
    r"\b(tech stack|stack|dependencies|package manager|structure|layout|overview|entry point|readme)\b",
]

RLM_PATTERNS = [
    r"\b(architecture|architectural|diagram|mermaid|flow|design|class hierarchy)\b",
    r"\b(how does|how do|why does|why is|explain|describe|trace|call graph|call chain|calls into|dependency graph|data flow|end-?to-?end|compare|refactor|optimize|debug|fix)\b",
    r"\b(risks?|concerns?|trade-?offs?|recommend|suggests?|pros and cons)\b",
    r"\b(above|before|earlier|previous|you said|we discussed|instead of)\b",
    r"\b(manually|step by step|in detail|thoroughly)\b",
]

_SECTION_HEADER = re.compile(r"^(ANSWER|NEED_FILES|UNSURE)\s*:?", re.IGNORECASE | re.MULTILINE)

_COMPLAINT_RE = re.compile(
    r"\bcontext is empty\b"
    r"|\b(i can't?|i cannot|i could n?ot|i am unable to)\b.{0,80}(access|see|view|read|retrieve).{0,80}(the )?(actual )?file (contents?|content)\b"
    r"|\bi (do n?ot|don't) have .{0,40}(the )?(file|actual) (contents?|content)\b"
    r"|(the )?(file|actual) (contents?|content) (are|is|were|was) (not|never) (available|provided|included|present|shown)\b"
    r"|no (file )?(contents?|content) (available|included|provided|present|shown)\b",
    re.IGNORECASE,
)


@dataclass
class RouterResult:
    answer: Optional[str]
    tier: str
    reason: str
    answer_source: str
    evidence_paths: list[str] = field(default_factory=list)
    direct_calls: int = 0
    direct_input_tokens: int = 0
    direct_output_tokens: int = 0
    rlm_input_tokens: int = 0
    rlm_output_tokens: int = 0
    rlm_iterations: int = 0
    elapsed_seconds: float = 0.0
    error: Optional[str] = None

    @property
    def input_tokens(self) -> int:
        return self.direct_input_tokens + self.rlm_input_tokens

    @property
    def output_tokens(self) -> int:
        return self.direct_output_tokens + self.rlm_output_tokens


@dataclass
class RouterContext:
    repo_root: str
    light_index: dict
    cfg: Config
    api_key: str
    rlm: RLM


def heuristic_route(question: str) -> tuple[Optional[str], str]:
    text = question.strip()
    if not text:
        return "RLM", "empty question"
    lower = text.lower()
    if len(text) < SHORT_QUESTION_CHARS:
        return "RLM", "short question likely refers to prior session context"
    if len(text) > LONG_QUESTION_CHARS:
        return "RLM", "long/multi-part question"
    for pattern in RLM_PATTERNS:
        if re.search(pattern, lower):
            return "RLM", f"matches broad-analysis signal: {pattern}"
    for pattern in META_PATTERNS:
        if re.search(pattern, lower):
            return "META", f"matches index-level signal: {pattern}"
    return None, "ambiguous"


def serialize_index(index: dict) -> str:
    summary = {
        "repo_name": index["repo_name"],
        "description": index["description"],
        "files": {
            path: {
                "language": meta.get("language"),
                "size_lines": meta.get("size_lines"),
                "imports": meta.get("imports", []),
            }
            for path, meta in index["files_metadata"].items()
        },
    }
    text = __import__("json").dumps(summary, indent=1, ensure_ascii=False)
    if len(text) > MAX_INDEX_CHARS:
        text = text[:MAX_INDEX_CHARS] + "\n... (truncated)"
    return text


def _client(ctx: RouterContext):
    from codemind import config as _cfg
    backend = _cfg.provider_backend(ctx.cfg.provider)
    kwargs = {
        "model_name": ctx.cfg.model,
        "api_key": ctx.api_key,
        "sampling_args": {"max_tokens": GAUGE_MAX_OUTPUT_TOKENS},
    }
    return get_client(backend, kwargs)


def _snapshot_tokens(client) -> tuple[int, int]:
    return sum(client.model_input_tokens.values()), sum(client.model_output_tokens.values())


def _named_files(question: str, file_tree: list[str]) -> list[str]:
    q = question.lower()
    matches = [p for p in file_tree if p.lower() in q]
    if not matches:
        matches = [p for p in file_tree if os.path.basename(p).lower() in q]
    return matches[:EVIDENCE_FILES_PER_ROUND]


def _resolve_paths(requested: list[str], file_tree: list[str]) -> list[str]:
    resolved = []
    seen = set()
    for path in requested[:EVIDENCE_FILES_PER_ROUND]:
        if path in file_tree:
            candidate = path
        else:
            matches = [p for p in file_tree if os.path.basename(p).lower() == os.path.basename(path).lower()]
            candidate = matches[0] if matches else None
        if candidate and candidate not in seen:
            seen.add(candidate)
            resolved.append(candidate)
    return resolved


def _retrieve(ctx: RouterContext, paths: list[str]) -> str:
    tree = ctx.light_index["file_tree"]
    out = []
    budget = DIRECT_BUDGET_CHARS
    for path in _resolve_paths(paths, tree):
        content = indexer.read_local_file(ctx.repo_root, path)
        if content.startswith(indexer.BLOCKED_PREFIX) or content.startswith("File not found"):
            continue
        if len(content) > SNIPPET_LIMIT_CHARS:
            head = content[:SNIPPET_LIMIT_CHARS - SNIPPET_TAIL_CHARS]
            tail = content[-SNIPPET_TAIL_CHARS:]
            content = head + "\n... [truncated middle] ...\n" + tail
        if budget - len(content) < 0:
            break
        out.append(f"FILE {path}:\n{content}")
        budget -= len(content)
    return "\n\n".join(out)


def _gauge_messages(question: str, index_text: str, evidence: str, allow_files: bool) -> list[dict]:
    custom = (
        "Do NOT request files. If the index alone is insufficient to answer "
        "reliably, respond with UNSURE."
        if not allow_files
        else (
            "You may request up to 4 specific files you need (only paths from "
            "the FILE TREE) and they will be read from disk before you answer."
        )
    )
    system = (
        "You answer questions about the source code in the provided index. "
        "Respond with EXACTLY ONE block, nothing else:\n\n"
        "ANSWER:<final answer to the user>\n"
        "OR\n"
        "NEED_FILES:path1, path2, path3, path4\n"
        "OR\n"
        "UNSURE\n\n"
        "Rules:\n"
        "- Never invent paths. Only paths present in the FILE TREE.\n"
        "- Never claim file contents you cannot see from the provided material.\n"
        "- If you can answer from what is provided, give ANSWER.\n"
        f"- {custom}\n"
        "- Keep ANSWER concise and directly on point."
    )
    user = f"QUESTION:\n{question}\n\nREPOSITORY INDEX:\n{index_text}\n"
    if evidence:
        user += f"\nFILE EXCERPTS:\n{evidence}\n"
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _parse_response(response: str, file_tree: list[str]) -> tuple[str, list[str]]:
    if not response:
        return "UNSURE", []
    match = _SECTION_HEADER.search(response.strip())
    if not match:
        return "UNSURE", []
    marker = match.group(1).upper()
    rest = response.strip()[match.end():].strip()
    if marker == "UNSURE":
        return "UNSURE", []
    if marker == "ANSWER":
        if _COMPLAINT_RE.search(rest):
            return "UNSURE", []
        return "ANSWER", [rest]
    if marker == "NEED_FILES":
        cleaned = re.sub(r"[\[\]\"']", "", rest)
        raw = [p.strip() for p in re.split(r"[,;\n]", cleaned) if p.strip()]
        valid = list(dict.fromkeys(p for p in raw if p in file_tree))
        return ("NEED_FILES", valid[:EVIDENCE_FILES_PER_ROUND]) if valid else ("UNSURE", [])
    return "UNSURE", []


def _escalate_to_rlm(ctx: RouterContext, question: str, reason: str) -> RouterResult:
    start = time.perf_counter()
    try:
        result = ctx.rlm.completion(prompt="", root_prompt=question)
    except Exception as exc:
        return RouterResult(
            answer=None, tier="RLM", reason=reason, answer_source="error",
            error=str(exc), elapsed_seconds=time.perf_counter() - start,
        )
    usage = rlm_engine.usage_from_result(result)
    return RouterResult(
        answer=result.response,
        tier="RLM",
        reason=reason,
        answer_source="rlm",
        rlm_input_tokens=usage["input_tokens"],
        rlm_output_tokens=usage["output_tokens"],
        rlm_iterations=usage["iterations"],
        elapsed_seconds=time.perf_counter() - start,
    )


def route_and_answer(ctx: RouterContext, question: str) -> RouterResult:
    start = time.perf_counter()
    index_text = serialize_index(ctx.light_index)
    file_tree = ctx.light_index["file_tree"]

    category, reason = heuristic_route(question)
    if category == "RLM":
        return _escalate_to_rlm(ctx, question, reason)
    if category == "META":
        tier, allow_files, route_reason = "META", False, reason
    else:
        tier, allow_files, route_reason = "DIRECT", True, "ambiguous -> gauge"

    client = _client(ctx)
    evidence_paths: list[str] = []
    evidence_text = ""
    prior_in, prior_out = _snapshot_tokens(client)

    named = _named_files(question, file_tree)
    if named and allow_files:
        evidence_paths = named
        evidence_text = _retrieve(ctx, named)
        route_reason += f"; preloaded named files {named}"

    for round_idx in range(GAUGE_ROUNDS):
        messages = _gauge_messages(question, index_text, evidence_text, allow_files)
        try:
            response = client.completion(messages, model=ctx.cfg.model)
        except Exception as exc:
            return _escalate_to_rlm(ctx, question, f"direct tier failed (round {round_idx}): {exc}")

        kind, payload = _parse_response(response, file_tree)
        if kind == "ANSWER":
            in_tok, out_tok = _snapshot_tokens(client)
            return RouterResult(
                answer=payload[0], tier=tier, reason=route_reason,
                answer_source=f"gauge_round_{round_idx}",
                evidence_paths=evidence_paths, direct_calls=round_idx + 1,
                direct_input_tokens=in_tok - prior_in,
                direct_output_tokens=out_tok - prior_out,
                elapsed_seconds=time.perf_counter() - start,
            )
        if kind == "NEED_FILES" and allow_files and round_idx < GAUGE_ROUNDS - 1:
            evidence_paths = payload
            evidence_text = _retrieve(ctx, payload)
            if not evidence_text:
                route_reason += f"; requested files unavailable ({payload})"
                break
            route_reason += f"; retrieved {payload}"
            continue
        break

    in_tok, out_tok = _snapshot_tokens(client)
    result = _escalate_to_rlm(ctx, question, route_reason)
    result.direct_calls = GAUGE_ROUNDS
    result.direct_input_tokens = in_tok - prior_in
    result.direct_output_tokens = out_tok - prior_out
    result.elapsed_seconds = time.perf_counter() - start
    return result
