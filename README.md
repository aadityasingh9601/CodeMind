As a fresh user (how “install like a tool” works)
Yes — for now they must have the source locally (clone this repo/branch). There’s no PyPI package published yet. pipx/uv tool install install a console command from a local project into an isolated environment (so codemind ends up on PATH).
git clone <repo-url> && cd codebase
git checkout tui

# option A: pipx (needs pipx installed)
pipx install .

# option B: uv (needs uv installed)
uv tool install .
Then (one-time per tool env) and run:
codemind doctor --apply-patch   # patches the installed `rlm` lib for session persistence
export OPENROUTER_API_KEY="sk-or-v1-..."
cd /path/to/any/local/repo
codemind                        # auto-detects repo root, builds lightweight index, opens TUI
Notes: Python 3.11+ required. Key can also be saved via codemind config set-key <key> (OS keyring) or AI_API_KEY env. State/indexes/sessions go to XDG dirs (~/.local/share/codemind/, config in ~/.config/codemind/). No-key smoke tests: codemind doctor --check, codemind index ., codemind config show.

# clean local dev env (repo root)
cd /home/aaditya/ws/ai/codebase
python -m venv .venv
source .venv/bin/activate
pip install -e .
codemind doctor --apply-patch   # needed once per fresh env (patches rlm)
export OPENROUTER_API_KEY="sk-or-v1-..."
codemind --repo .