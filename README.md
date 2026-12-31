# codemind

`codemind` is a local terminal app for asking questions about a codebase. It indexes a local repo into a lightweight metadata JSON, then answers with a tiered router (META / DIRECT / RLM) using your configured LLM provider.

## Requirements

- Python 3.11+
- A local clone of this repo/branch (no PyPI package yet)
- An API key for a supported provider (or a provider env var)

## Install (local)

```bash
git clone <repo-url> && cd codebase
git checkout tui

# option A: pipx
pipx install .

# option B: uv
uv tool install .
```

One-time per tool environment (patches the installed `rlm` package for session persistence and local REPL guardrails):

```bash
codemind doctor --apply-patch
codemind doctor --check
```

## Quick start

```bash
cd /path/to/any/local/repo
codemind
```

On first run, if no key is configured, `codemind` opens the TUI and asks you to use `/connect`.

Inside the TUI:

- `/connect` — pick provider, pick model, open provider key URL, paste API key (masked)
- `/model` — change model (current session is rebuilt when needed)
- `/sessions` — pick/resume a saved session
- `/rename <name>` — rename current session
- `/usage` — show per-query token usage
- `/index` — force-rebuild `codebase_lightweight.json` (normally automatic)
- `/config` — show active config
- `/help` — command list

One-shot question:

```bash
codemind "where is the router implemented?"
```

## Providers and keys

Supported providers: OpenRouter, OpenAI, Anthropic, Google.

Key resolution (per selected provider): provider env var > OS keyring (`service=codemind`) > local secrets file.

Local secrets fallback: `~/.config/codemind/secrets.json` (or `$XDG_CONFIG_HOME/codemind/secrets.json`), written with mode `0600`. This is only used when no OS keyring backend is available.

Provider env vars:

- OpenRouter: `OPENROUTER_API_KEY` (also accepts `AI_API_KEY`)
- OpenAI: `OPENAI_API_KEY`
- Anthropic: `ANTHROPIC_API_KEY`
- Google: `GEMINI_API_KEY` or `GOOGLE_API_KEY`

Manual key commands:

```bash
codemind config show
codemind config set-key <api-key> [provider]
codemind config delete-key [provider]
```

## Index freshness

`codebase_lightweight.json` is cached per repository under the XDG data dir.

- It is refreshed automatically on startup, when resuming a session, and before each question if the repo changed (new/edited/deleted indexed files, `.codemindignore` changes, or a new git HEAD).
- Use `/index` or `codemind --reindex` to force a full rebuild at any time.

## Data locations (XDG)

- Config: `~/.config/codemind/config.toml`
- Secrets fallback: `~/.config/codemind/secrets.json` (`0600`)
- Data: `~/.local/share/codemind/` (`codemind.db`, indexes, session dill state)
- State/logs/history: `~/.local/state/codemind/`

## Security scope

`codemind` is designed for local, read-only codebase Q&A.

- Reads stay inside the selected repo root (realpath containment).
- Built-in denies block secrets/keys/credentials/generated dirs (for example `.env*`, private keys/certs, `.git`, `node_modules`, `.venv`, caches).
- `.codemindignore` adds extra excludes, but cannot re-allow built-in denies.
- RLM REPL runs in-process with guarded builtins/import allowlist, AST validation, and no write/exec/network helpers.
- Session state is stored locally (`codemind.db` + dill); treat local machine/user account as the trust boundary.

This is **not** an OS-level sandbox (no Docker/nsjail/bubblewrap container isolation). Do not run it on untrusted repos with untrusted prompts as a substitute for OS isolation.

## Development

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
codemind doctor --apply-patch
PYTHONDONTWRITEBYTECODE=1 ./.venv/bin/python -m pytest -q
```

Do not move an existing `venv` with hardcoded paths; create a fresh `.venv` instead.
