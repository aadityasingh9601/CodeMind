"""Command-line entry point for codemind."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table

from codemind import (
    __version__, config, db, indexer, patch_rlm, paths,
    repo as repo_mod, session_store, tui,
)

SUBCOMMANDS = {"index", "sessions", "usage", "config", "doctor", "version"}


def _build_main_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="codemind",
        description="Terminal codebase Q&A powered by a Recursive Language Model.",
    )
    p.add_argument("-r", "--repo", help="Path to a local repository (default: auto-detect from cwd).")
    p.add_argument("--resume", metavar="SESSION_ID", help="Resume a saved session.")
    p.add_argument("--reindex", action="store_true", help="Rebuild codebase_lightweight.json.")
    p.add_argument("--data-dir", help="Override the data directory.")
    p.add_argument("question", nargs="?", help="Ask a single question and exit (non-interactive).")
    return p


def _build_sub_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="codemind", description="Terminal codebase Q&A.")
    sub = p.add_subparsers(dest="command", required=True)

    idx = sub.add_parser("index", help="Build codebase_lightweight.json for a repo.")
    idx.add_argument("path", nargs="?", help="Repo path (default: auto-detect).")
    idx.add_argument("--output", help="Output JSON path.")

    sub.add_parser("sessions", help="List saved sessions.")
    usage = sub.add_parser("usage", help="Show token usage for a session.")
    usage.add_argument("session_id", nargs="?")
    usage.add_argument("--all", action="store_true", help="Show totals across all sessions.")

    cfg = sub.add_parser("config", help="Manage configuration and API key.")
    cfg.add_argument("action", nargs="?", default="show", choices=["show", "set-key", "delete-key", "set"])
    cfg.add_argument("args", nargs="*")

    doc = sub.add_parser("doctor", help="Check/apply the required rlm library patch.")
    doc.add_argument("--apply-patch", action="store_true")
    doc.add_argument("--check", action="store_true")

    sub.add_parser("version", help="Print version.")
    return p


def _doctor(apply_patch: bool, check_only: bool) -> int:
    console = Console()
    try:
        rlm_path = patch_rlm.find_rlm_rlm_py()
        prompts_path = patch_rlm.find_rlm_prompts_py(rlm_path)
        local_repl_path = patch_rlm.find_rlm_local_repl_py(rlm_path)
    except FileNotFoundError as e:
        console.print(f"[red]{e}[/red]")
        return 1
    rlm_content = rlm_path.read_text()
    prompts_content = prompts_path.read_text()
    local_repl_content = local_repl_path.read_text()
    patched = patch_rlm.is_patched(rlm_content)
    prompts_patched = patch_rlm.is_prompts_patched(prompts_content)
    local_repl_patched = patch_rlm.is_local_repl_patched(local_repl_content)
    console.print(f"rlm/core/rlm.py          : {'patched' if patched else 'NOT patched'} ({rlm_path})")
    console.print(f"rlm/utils/prompts.py     : {'patched' if prompts_patched else 'NOT patched'} ({prompts_path})")
    console.print(f"rlm/environments/local_repl.py : {'patched' if local_repl_patched else 'NOT patched'} ({local_repl_path})")
    if not check_only and apply_patch:
        if not patched:
            rlm_path.write_text(patch_rlm.apply_patch(rlm_content))
            console.print("[green]Applied rlm.py patch.[/green]")
        if not prompts_patched:
            prompts_path.write_text(patch_rlm.apply_prompts_patch(prompts_content))
            console.print("[green]Applied prompts.py patch.[/green]")
        if not local_repl_patched:
            local_repl_path.write_text(patch_rlm.apply_local_repl_patch(local_repl_content))
            console.print("[green]Applied local_repl.py patch.[/green]")
    elif not patched or not prompts_patched or not local_repl_patched:
        console.print("[yellow]Run `codemind doctor --apply-patch` to enable persistence and REPL AST guardrails.[/yellow]")
    return 0


def _config_command(action: str, args: list[str]) -> int:
    console = Console()
    cfg = config.load_config()
    if action == "show":
        console.print(f"config: {paths.config_file()}")
        console.print(f"data:   {paths.data_dir()}")
        console.print(f"provider: {cfg.provider}")
        console.print(f"key:    {config.key_source(cfg.provider)}")
        console.print(f"sandbox: {config.SECURITY_POLICY}")
        console.print(cfg)
        return 0
    if action == "set-key":
        if not args:
            console.print("[red]Usage: codemind config set-key <api-key> [provider][/red]")
            return 1
        provider = args[1] if len(args) > 1 else cfg.provider
        try:
            where = config.store_api_key(args[0], provider)
        except Exception as e:
            console.print(f"[red]Could not store key: {config.redact(str(e), args[0])}[/red]")
            return 1
        console.print(f"[green]API key stored ({where}).[/green]")
        if where.startswith("file:"):
            console.print("[yellow]No OS keyring backend found; stored in a chmod-600 local file.[/yellow]")
        return 0
    if action == "delete-key":
        provider = args[0] if args else cfg.provider
        config.delete_api_key(provider)
        console.print(f"[green]API key removed for {provider}.[/green]")
        return 0
    if action == "set":
        if len(args) != 2:
            console.print("[red]Usage: codemind config set <key> <value>[/red]")
            return 1
        key, value = args
        if key not in cfg.__dict__ or key == "extra":
            console.print(f"[red]Unknown config key: {key}[/red]")
            return 1
        try:
            setattr(cfg, key, config._coerce(key, value))
        except (TypeError, ValueError):
            console.print(f"[red]Invalid value for {key}: {value}[/red]")
            return 1
        config.save_config(cfg)
        console.print(f"[green]{key} = {getattr(cfg, key)}[/green]")
        return 0
    return 1


def _repo_hash_from_cwd() -> str | None:
    try:
        return repo_mod.repo_hash(repo_mod.resolve_repo_root())
    except Exception:
        return None


def _sessions_command() -> int:
    console = Console()
    db.init_db()
    rows = db.list_sessions(repo_hash=_repo_hash_from_cwd())
    table = Table(title="Sessions")
    for col in ("Name", "ID", "Repo", "Updated", "Msgs", "Tokens"):
        table.add_column(col)
    for r in rows:
        table.add_row(
            r["title"], r["id"], r["repo_name"], r["updated_at"],
            str(r["message_count"]), str(r["total_tokens"]),
        )
    console.print(table)
    return 0


def _usage_command(session_id: str | None, show_all: bool) -> int:
    console = Console()
    db.init_db()
    if show_all:
        rows = db.list_usage_by_session()
        table = Table(title="Token usage by session")
        for col in ("Session", "Queries", "In", "Out", "Total"):
            table.add_column(col)
        for row in rows:
            table.add_row(*(str(x) for x in row))
        console.print(table)
        return 0
    if not session_id:
        console.print("[red]Usage: codemind usage <session_id> | --all[/red]")
        return 1
    rows = db.list_usage(session_id)
    totals = db.usage_totals(session_id)
    table = Table(title=f"Usage — {session_id}")
    for col in ("#", "Tier", "In", "Out", "Iter", "Time", "Question"):
        table.add_column(col)
    for i, r in enumerate(rows, 1):
        table.add_row(
            str(i), r["tier"], str(r["input_tokens"]), str(r["output_tokens"]),
            str(r["iterations"]), f"{r['duration_ms'] / 1000:.1f}s", r["question"][:60],
        )
    console.print(table)
    console.print(f"Total: {totals}")
    return 0


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] in SUBCOMMANDS:
        args = _build_sub_parser().parse_args(raw)
        paths.ensure_dirs()
        if args.command == "version":
            print(__version__)
            return 0
        if args.command == "doctor":
            return _doctor(args.apply_patch, args.check)
        if args.command == "config":
            return _config_command(args.action, args.args)
        if args.command == "sessions":
            return _sessions_command()
        if args.command == "usage":
            return _usage_command(args.session_id, args.all)
        if args.command == "index":
            root = repo_mod.resolve_repo_root(args.path)
            out = args.output or str(repo_mod.index_path_for(root))
            info = repo_mod.ensure_index(root, force=True)
            index = repo_mod.load_index(info.index_path)
            if args.output:
                Path(out).parent.mkdir(parents=True, exist_ok=True)
                Path(out).write_text(json.dumps(index, indent=2), encoding="utf-8")
            Console().print(f"[green]Built {out} ({len(index['file_tree'])} files)[/green]")
            return 0

    args = _build_main_parser().parse_args(raw)
    console = Console()
    if args.data_dir:
        os.environ["CODEMIND_DATA_DIR"] = args.data_dir
    paths.ensure_dirs()

    cfg = config.load_config()
    api_key = config.resolve_api_key(cfg.provider)
    if not api_key:
        found = config.resolve_any_api_key()
        if found:
            cfg.provider, api_key = found
            config.save_config(cfg)
    try:
        root = repo_mod.resolve_repo_root(args.repo)
        if args.question:
            if not api_key:
                console.print("[red]No API key found.[/red] Run `codemind` and use /connect, or set a provider env var (see `codemind config show`).")
                return 1
            ws = session_store.bootstrap(
                root, cfg, api_key,
                force_reindex=args.reindex,
                session_id=args.resume,
            )
            try:
                with console.status("[cyan]Thinking...[/cyan]", spinner="dots"):
                    result = session_store.ask(ws, args.question)
                console.print(Markdown(result.answer or f"[Error] {result.error}"))
                console.print(
                    f"[dim]tier={result.tier} | in={result.input_tokens} out={result.output_tokens} "
                    f"| iter={result.rlm_iterations} | {result.elapsed_seconds:.1f}s[/dim]"
                )
                return 0
            finally:
                session_store.close(ws)

        ws = None
        if api_key:
            try:
                ws = session_store.bootstrap(
                    root, cfg, api_key,
                    force_reindex=args.reindex,
                    session_id=args.resume,
                )
            except Exception as e:
                console.print(f"[yellow]Could not start session: {config.redact(str(e), api_key)}[/yellow]")
                console.print("[dim]Use /connect to configure a provider, model, and API key.[/dim]")
        else:
            console.print("[yellow]No API key configured.[/yellow] Type [bold]/connect[/bold] to select a provider, model, and enter your API key.")

        tui.TUI(cfg, root=root, ws=ws).run()
        return 0
    except (KeyboardInterrupt, EOFError):
        return 0
    except Exception as e:
        console.print(f"[red]{config.redact(str(e), api_key)}[/red]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
