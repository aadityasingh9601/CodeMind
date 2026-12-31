# CodeMind (TUI)

## Introduction

**CodeMind is an AI codebase analyzer built to help developers onboard onto unfamiliar repositories faster and contribute to open-source projects more effectively.** Give it a repository — a GitHub URL in the web app, or a local clone in this TUI branch — and ask natural-language questions about it. CodeMind ingests the codebase into a lightweight index, then reads the real source files on demand to answer with explanations grounded in the code and cited file paths.

Unlike RAG-based approaches that split code into fixed chunks and retrieve a handful of snippets, CodeMind uses a **Recursive Language Model (RLM)** architecture. It places the repository's context in a `context` variable inside a persistent Python REPL and lets the model **write Python code to traverse that context dynamically** — fetching exact files, following imports, searching keywords, and delegating large work to sub-LLMs. This avoids the **context rot and scaling limits** of stuffing a whole codebase (or brittle retrieved chunks) into one prompt, so answers stay grounded even on large, real-world projects.

> This is the **TUI branch**: a local terminal app that analyzes a local clone. The `webui` branch accepts a GitHub repo URL through a browser.

![CodeMind TUI demo](https://placehold.co/1200x675/f8fafc/475569?text=CodeMind+TUI+Demo+%E2%80%94+replace+with+screenshot+or+video)

> **Demo placeholder:** replace the image above with a screenshot, GIF, or short video of the TUI in action (see [Demo](#demo)).

## Table of Contents

- [Introduction](#introduction)
- [What It Does](#what-it-does)
- [Demo](#demo)
- [Architecture](#architecture)
  - [How the Router Picks a Tier](#how-the-router-picks-a-tier)
  - [What Is an RLM and Why It Matters](#what-is-an-rlm-and-why-it-matters)
- [Project Structure](#project-structure)
- [Setup](#setup)
  - [Requirements](#requirements)
  - [1. Install from a local clone](#1-install-from-a-local-clone)
  - [2. Apply the one-time RLM patch](#2-apply-the-one-time-rlm-patch)
  - [3. Start CodeMind](#3-start-codemind)
- [Usage](#usage)
  - [TUI commands](#tui-commands)
  - [CLI commands](#cli-commands)
  - [Providers and API keys](#providers-and-api-keys)
  - [Index freshness](#index-freshness)
  - [Where files are stored](#where-files-are-stored)
- [Security Scope](#security-scope)
- [Development](#development)
- [Author](#author)
- [License](#license)

## What It Does

- **Indexes your local repo** into a small metadata file (`codebase_lightweight.json`): file tree, line counts, languages, and imports. Full file contents are never dumped into the index.
- **Answers questions with a tiered router** so simple questions stay fast and cheap, while broad questions get deeper analysis.
- **Reads real source files on demand** through guarded, read-only helpers — answers cite exact file paths.
- **Remembers your sessions**: chat history, used files, token usage, and REPL state are saved locally so you can resume later.
- **Supports multiple LLM providers** (OpenRouter, OpenAI, Anthropic, Google) with a dropdown for models and an interactive `/connect` setup flow.
- **Keeps secrets out of config files** by using environment variables or your OS keyring first, with a `0600` local file only as a fallback.
- **Runs fully locally** — no server, no account, no upload of your repository to a third-party index service (only the prompts you choose to send go to your LLM provider).

## Demo

<!-- Replace the placeholder below with a real screenshot, GIF, or video of the TUI. -->
[![CodeMind TUI demo](https://placehold.co/1200x675/f8fafc/475569?text=CodeMind+TUI+Demo+%E2%80%94+replace+with+screenshot+or+video)](https://placehold.co/1200x675/f8fafc/475569?text=CodeMind+TUI+Demo+%E2%80%94+replace+with+screenshot+or+video)

Suggested things to capture in the demo:

1. Starting `codemind` inside a repo and running `/connect`.
2. Asking a short question (META or DIRECT tier) and seeing a cited answer.
3. Asking a broader question that escalates to the RLM tier.
4. Running `/sessions`, `/usage`, and `/model`.

> To add a local recording, save it under `docs/` (for example `docs/demo.gif`) and replace the image URL above with `docs/demo.gif`.

## Architecture

```mermaid
flowchart TB
    User([You in the terminal])

    subgraph App["codemind — one local process"]
        TUI["TUI / CLI\nRich + prompt_toolkit"]
        Session["Session store\nSQLite history + dill REPL state"]
        Repo["Repo cache\ncodebase_lightweight.json"]
        Router{"Query router\nMETA / DIRECT / RLM"}
        Meta["META\nindex metadata only"]
        Direct["DIRECT\nread a few named files"]
        RLM["RLM\npersistent Python REPL"]
        Guards["Guardrails\nread-only jail + AST checks"]
    end

    Provider["LLM Provider\nOpenRouter / OpenAI / Anthropic / Google"]
    Files["Your local repo files"]
    Key["Key source\nenv var > OS keyring > 0600 file"]

    User --> TUI
    TUI --> Session
    Session --> Repo
    TUI --> Router
    Router --> Meta
    Router --> Direct
    Router --> RLM
    Meta --> Provider
    Direct --> Provider
    RLM --> Provider
    Direct --> Guards
    RLM --> Guards
    Guards --> Files
    Repo --> Files
    TUI --> Key
    Session --> Key
    Key --> Provider
```

Everything runs in your terminal process. The LLM provider is the only external service, and it receives only the prompts/context that CodeMind sends.

### How the Router Picks a Tier

| Tier | When | What it uses |
| --- | --- | --- |
| **META** | "How many files?", "list dependencies", "what's the structure?" | Only `codebase_lightweight.json` — no file reads |
| **DIRECT** | A question naming specific files | The index plus up to 4 requested files read on demand |
| **RLM** | Architecture, "how does X work", debugging, multi-step or follow-up questions | A persistent Python REPL that can read files, search, and spawn sub-LLM calls |

If a cheap tier is unsure, the question escalates to the next tier automatically. Every query records which tier answered it (shown in `/usage`).

### What Is an RLM and Why It Matters

**RLM** stands for *Recursive Language Model*. Instead of stuffing an entire repository into one giant prompt, CodeMind gives the model a small **persistent Python REPL**:

- `context` starts as **metadata only** (file tree, line counts, imports) from `codebase_lightweight.json`.
- The model writes short Python blocks to call plain helper functions: `get_file_content(path)`, `get_multiple_files([...])`, and `search_files_by_keyword(keyword)`.
- For large files or big multi-file questions, it can delegate to sub-LLMs (`llm_query`, `rlm_query`) instead of printing whole files into its own context.
- It submits an answer by setting `answer["content"] = "..."` and `answer["ready"] = True`.

**Why it matters:** this scales to real repositories without blowing up the token window, handles questions that require following imports or tracing execution across several files, and keeps token costs lower than always sending the whole codebase. The REPL is jailed in-process (see [Security Scope](#security-scope)), so the model can read code but cannot write files or run shell commands.

## Project Structure

```text
.
├── pyproject.toml              # package metadata, dependencies, `codemind` CLI entry point
├── codemind/
│   ├── cli.py                  # CLI entry point: doctor, config, index, sessions, usage
│   ├── tui.py                  # interactive terminal UI (Rich + prompt_toolkit)
│   ├── router.py               # META / DIRECT / RLM routing and escalation
│   ├── session_store.py        # bootstrap, resume, ask, refresh_index, rebuild_for_model
│   ├── rlm_engine.py           # builds the RLM, injects setup_code, updates REPL context
│   ├── guardrails.py           # read-only open, import allowlist, guarded getattr, AST checks
│   ├── patch_rlm.py            # one-time 3-file patch for the installed `rlm` library
│   ├── indexer.py              # lightweight index builder + guarded local file readers
│   ├── repo.py                 # repo root detection + index cache freshness
│   ├── config.py               # providers, models, settings, API key storage, redaction
│   ├── db.py                   # SQLite schema: sessions, messages, usage
│   ├── paths.py                # XDG base paths
│   ├── persistent_session.py   # dill save/load helpers
│   ├── codebase_helpers.py     # helper functions injected into the RLM REPL
│   ├── prompt.py               # RLM system prompt and root prompt
│   └── __main__.py             # `python -m codemind`
└── tests/                      # pytest suite: guardrails, indexer, router, TUI, sessions, keys
```

## Setup

### Requirements

- **Python 3.11+**
- **pipx** or **uv** (recommended for installing CLI tools cleanly)
- An **API key** for at least one supported provider. OpenRouter has free models, so you can try it without paying.

### 1. Install from a local clone

There is no PyPI package yet — install from this repo's `tui` branch:

```bash
git clone https://github.com/aadityasingh9601/CodeMind.git
cd CodeMind
git checkout tui
```

Then pick one:

```bash
pipx install .      # option A: pipx
# or
uv tool install .   # option B: uv
```

### 2. Apply the one-time RLM patch

`codemind` relies on a small patch to the installed `rlm` library for REPL state persistence, a turn-budget nudge, and AST guardrails. Run this **once per tool environment**:

```bash
codemind doctor --apply-patch
codemind doctor --check
```

All three lines should say `patched`:

- `rlm/core/rlm.py`
- `rlm/utils/prompts.py`
- `rlm/environments/local_repl.py`

If you ever reinstall or upgrade `rlm`, run `codemind doctor --apply-patch` again.

### 3. Start CodeMind

```bash
cd /path/to/any/local/repo
codemind
```

On first run, type `/connect` to pick a provider, pick a model, and paste your API key (masked input). The key is stored securely; see [Providers and API keys](#providers-and-api-keys).

Ask a one-shot question without opening the TUI:

```bash
codemind "where is the query router implemented?"
```

## Usage

### TUI commands

| Command | What it does |
| --- | --- |
| `/help` | Show the command list |
| `/connect` | Pick provider + model, open the key URL, and store an API key |
| `/model` | Open the model dropdown (or `/model <name>` to set one directly) |
| `/new` | Start a new session in this repo |
| `/sessions` | Open the interactive session picker (arrow keys, click, `Esc` to cancel) |
| `/resume <id>` | Resume a saved session by ID |
| `/rename <name>` | Rename the current session |
| `/index` | Force-rebuild `codebase_lightweight.json` (normally automatic) |
| `/usage` | Show per-query tier and token usage for this session |
| `/config` | Show active model, key source, sandbox policy, and paths |
| `/quit`, `/exit` | Exit the TUI |

Interactive dropdowns support arrow keys, mouse clicks, `Enter` to confirm, and `Esc` to cancel.

### CLI commands

| Command | What it does |
| --- | --- |
| `codemind "question"` | Ask one question and exit |
| `codemind --repo <path> "question"` | Ask about a specific local repo |
| `codemind --resume <id> "question"` | Continue a saved session |
| `codemind --reindex` | Force a rebuild before answering |
| `codemind index [path] [--output <file>]` | Build the index and optionally copy the JSON |
| `codemind sessions` | List saved sessions |
| `codemind usage <session_id> \| --all` | Show token usage |
| `codemind config show` | Show config, active provider, key source, sandbox policy |
| `codemind config set-key <key> [provider]` | Store an API key manually |
| `codemind config delete-key [provider]` | Remove a stored API key |
| `codemind config set <key> <value>` | Change a config value (for example `max_budget`) |
| `codemind doctor --apply-patch / --check` | Apply / verify the `rlm` patches |
| `codemind version` | Print version |

### Providers and API keys

Supported providers: **OpenRouter**, **OpenAI**, **Anthropic**, **Google**.

Key resolution, in order (per provider):

1. **Environment variable**
2. **OS keyring** (`service=codemind`, `username=<provider>`)
3. **Local secrets file**: `~/.config/codemind/secrets.json` (mode `0600`), used only when no OS keyring backend is available

Environment variables:

| Provider | Env var(s) |
| --- | --- |
| OpenRouter | `OPENROUTER_API_KEY` (also accepts `AI_API_KEY`) |
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| Google | `GEMINI_API_KEY` or `GOOGLE_API_KEY` |

Secrets are never written to `config.toml` or the SQLite database, and API keys are redacted from displayed errors.

### Index freshness

`codebase_lightweight.json` is cached per repository under the XDG data directory.

- **Automatic refresh**: on startup, when resuming a session, and before each question if indexed files were added, edited, or deleted, `.codemindignore` changed, or git HEAD moved.
- **Manual refresh**: `/index` inside the TUI, or `codemind --reindex` from the CLI. Both also update the active router and REPL context.

You can add a `.codemindignore` file in your repo to exclude extra paths. It adds excludes on top of the built-in security denies — it cannot re-allow blocked secrets.

### Where files are stored

| Purpose | Path |
| --- | --- |
| Config (no secrets) | `~/.config/codemind/config.toml` |
| Secrets fallback (`0600`) | `~/.config/codemind/secrets.json` |
| SQLite DB, indexes, session state | `~/.local/share/codemind/` |
| Prompt history, logs | `~/.local/state/codemind/` |

These follow `$XDG_CONFIG_HOME`, `$XDG_DATA_HOME`, and `$XDG_STATE_HOME` when set.

## Security Scope

`codemind` is designed for local, read-only codebase Q&A.

- Reads stay inside the selected repo root (realpath containment), including symlink target checks.
- Built-in denies block secrets, keys, credentials, and generated directories (for example `.env*`, `.pem`, `.key`, `.git`, `node_modules`, `.venv`, caches).
- `.codemindignore` adds extra excludes, but cannot re-allow built-in denies.
- The RLM REPL runs **in-process** with guarded builtins, a stdlib import allowlist, AST validation before execution, and no write/exec/network helpers.
- Session state is stored locally (`codemind.db` + dill); treat your local machine and user account as the trust boundary.

This is **not** an OS-level sandbox (no Docker/nsjail/bubblewrap isolation). Do not use it on untrusted repos with untrusted prompts as a substitute for OS isolation.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
codemind doctor --apply-patch
PYTHONDONTWRITEBYTECODE=1 ./.venv/bin/python -m pytest -q
```

Do not move an existing `venv` with hardcoded paths; create a fresh `.venv` instead.

## Author

**Aaditya Singh** — [github.com/aadityasingh9601](https://github.com/aadityasingh9601)

## License

There is no `LICENSE` file in this branch yet. Treat this as a personal / portfolio project; all rights are reserved unless a license is added. To open-source it, add a `LICENSE` file (for example MIT) and link it here.
