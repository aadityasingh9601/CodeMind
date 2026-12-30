"""Interactive TUI REPL using Rich + Prompt Toolkit."""

from __future__ import annotations

from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.history import FileHistory
from prompt_toolkit.shortcuts import choice
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from codemind import config, db, paths, session_store

COMMANDS = [
    "/help", "/new", "/sessions", "/resume", "/rename", "/index",
    "/usage", "/model", "/config", "/quit", "/exit",
]


class TUI:
    def __init__(self, ws: session_store.Workspace, cfg: config.Config, db_path: Path | None = None):
        self.ws = ws
        self.cfg = cfg
        self.db_path = db_path
        self.console = Console()
        self.history_file = paths.state_dir() / "prompt_history"
        self.history_file.parent.mkdir(parents=True, exist_ok=True)
        self.prompt: PromptSession = PromptSession(
            history=FileHistory(str(self.history_file)),
            auto_suggest=AutoSuggestFromHistory(),
            completer=WordCompleter(COMMANDS, ignore_case=True),
            complete_while_typing=True,
        )

    def _session_title(self) -> str:
        row = db.get_session(self.ws.session_id, db_path=self.db_path)
        return (row["title"] if row else self.ws.session_id)

    def header(self) -> None:
        info = self.ws.repo
        head = (info.head_sha or "no git")[:8]
        title = self._session_title()
        self.console.print(
            Panel(
                f"[bold cyan]{info.name}[/bold cyan]  [dim]{info.root}[/dim]\n"
                f"head: [green]{head}[/green] | files: {len(self.ws.index['file_tree'])} | "
                f"session: [yellow]{title}[/yellow] [dim]({self.ws.session_id})[/dim] | model: {self.cfg.model}",
                title="codemind",
                border_style="cyan",
            )
        )
        self.console.print("[dim]Type /help for commands. Use Tab to complete command names.[/dim]")

    def _render_history(self, limit: int = 200) -> None:
        messages = db.list_messages(self.ws.session_id, db_path=self.db_path)
        if not messages:
            self.console.print("[dim]No previous messages in this session.[/dim]")
            return
        self.console.print(Panel(f"Resumed conversation ({len(messages)} messages)", border_style="blue"))
        shown = messages[-limit:]
        if len(messages) > len(shown):
            self.console.print(f"[dim]... showing last {len(shown)} of {len(messages)} messages ...[/dim]")
        for msg in shown:
            role = msg["role"]
            if role == "user":
                self.console.print(Text("you:", style="bold green"))
                self.console.print(msg["content"])
            else:
                self.console.print(Text("codemind:", style="bold cyan"))
                self.console.print(Markdown(msg["content"]))
            self.console.print()

    def _usage_table(self) -> None:
        rows = db.list_usage(self.ws.session_id, db_path=self.db_path)
        totals = db.usage_totals(self.ws.session_id, db_path=self.db_path)
        table = Table(title=f"Usage — {self._session_title()} ({self.ws.session_id})")
        table.add_column("#", justify="right")
        table.add_column("Tier")
        table.add_column("In", justify="right")
        table.add_column("Out", justify="right")
        table.add_column("Iter", justify="right")
        table.add_column("Time", justify="right")
        table.add_column("Question", max_width=60)
        for i, r in enumerate(rows, 1):
            table.add_row(
                str(i), r["tier"], str(r["input_tokens"]), str(r["output_tokens"]),
                str(r["iterations"]), f"{r['duration_ms'] / 1000:.1f}s", r["question"][:60],
            )
        self.console.print(table)
        self.console.print(
            f"[bold]Total:[/bold] {totals['queries']} queries | "
            f"in {totals['input_tokens']} | out {totals['output_tokens']} | "
            f"total {totals['total_tokens']} tokens"
        )

    def _show_config(self) -> None:
        self.console.print(
            f"model: {self.cfg.model}\n"
            f"api key: {config.key_source()}\n"
            f"max_iterations: {self.cfg.max_iterations} | max_timeout: {self.cfg.max_timeout}s | "
            f"max_budget: {self.cfg.max_budget}\n"
            f"data dir: {paths.data_dir()}\n"
            f"config: {paths.config_file()}"
        )

    def _update_model(self, model: str) -> None:
        self.cfg.model = model.strip()
        config.save_config(self.cfg)
        self.console.print(f"[green]Model set to {self.cfg.model}[/green] (takes effect on next query/restart)")
        self.ws.router_ctx.cfg = self.cfg

    def _switch_session(self, session_id: str) -> None:
        session_store.close(self.ws)
        self.ws = session_store.bootstrap(
            self.ws.repo.root, self.cfg, self.ws.api_key,
            session_id=session_id, db_path=self.db_path,
        )
        self.console.print(f"[green]Resumed:[/green] {self._session_title()} [dim]({self.ws.session_id})[/dim]")
        self._render_history()

    def _pick_session(self) -> None:
        rows = db.list_sessions(self.ws.repo.repo_hash, db_path=self.db_path)
        if not rows:
            self.console.print("[dim]No sessions for this repo yet.[/dim]")
            return
        options = []
        for r in rows:
            label = (
                f"{r['title']}  [{r['updated_at']}]  "
                f"msgs={r['message_count']} tokens={r['total_tokens']}  ({r['id']})"
            )
            if r["id"] == self.ws.session_id:
                label += "  [current]"
            options.append((r["id"], label))
        options.append(("__cancel__", "Cancel"))
        try:
            selected = choice(
                message="Select a session to resume:",
                options=options,
                default=self.ws.session_id,
                mouse_support=True,
                bottom_toolbar="Up/Down or click to select  •  Enter to resume  •  Esc to cancel",
            )
        except (KeyboardInterrupt, EOFError):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if not selected or selected == "__cancel__" or selected == self.ws.session_id:
            return
        try:
            self._switch_session(selected)
        except (LookupError, ValueError, FileNotFoundError) as e:
            self.console.print(f"[red]{config.redact(str(e), self.ws.api_key)}[/red]")

    def _handle_command(self, line: str) -> bool:
        parts = line.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/quit", "/exit"):
            return True
        if cmd == "/help":
            self.console.print(
                "[bold]Commands[/bold]\n"
                "/help                  show this help\n"
                "/new                   start a new session in this repo\n"
                "/sessions              pick and resume a session (arrow keys + Enter)\n"
                "/resume <id>           resume a session by id\n"
                "/rename <name>         rename the current session\n"
                "/index                 rebuild codebase_lightweight.json\n"
                "/usage                 per-query and session token usage\n"
                "/model <name>          set the OpenRouter model\n"
                "/config                show config\n"
                "/quit                  exit"
            )
        elif cmd == "/new":
            session_store.close(self.ws)
            self.ws = session_store.bootstrap(self.ws.repo.root, self.cfg, self.ws.api_key, db_path=self.db_path)
            self.console.print(f"[green]New session:[/green] {self._session_title()} [dim]({self.ws.session_id})[/dim]")
        elif cmd == "/sessions":
            self._pick_session()
        elif cmd == "/resume":
            if not arg:
                self._pick_session()
            else:
                try:
                    self._switch_session(arg)
                except (LookupError, ValueError, FileNotFoundError) as e:
                    self.console.print(f"[red]{config.redact(str(e), self.ws.api_key)}[/red]")
        elif cmd == "/rename":
            if not arg:
                self.console.print("[red]Usage: /rename <new session name>[/red]")
            else:
                db.rename_session(self.ws.session_id, arg, db_path=self.db_path)
                self.console.print(f"[green]Renamed session to:[/green] {arg}")
        elif cmd == "/index":
            session_store.close(self.ws)
            self.ws = session_store.bootstrap(
                self.ws.repo.root, self.cfg, self.ws.api_key,
                force_reindex=True, session_id=self.ws.session_id, db_path=self.db_path,
            )
            self.console.print(f"[green]Reindexed: {len(self.ws.index['file_tree'])} files[/green]")
        elif cmd == "/usage":
            self._usage_table()
        elif cmd == "/model":
            if arg:
                self._update_model(arg)
            else:
                self.console.print(f"model: {self.cfg.model}")
        elif cmd == "/config":
            self._show_config()
        else:
            self.console.print(f"[red]Unknown command: {cmd} (try /help)[/red]")
        return False

    def run(self) -> None:
        self.header()
        while True:
            try:
                text = self.prompt.prompt("codemind > ")
            except (KeyboardInterrupt, EOFError):
                self.console.print("\n[dim]Goodbye.[/dim]")
                break
            line = text.strip()
            if not line:
                continue
            if line.startswith("/"):
                if self._handle_command(line):
                    break
                continue
            with self.console.status("[cyan]Thinking...[/cyan]", spinner="dots"):
                try:
                    result = session_store.ask(self.ws, line, db_path=self.db_path)
                except Exception as exc:
                    self.console.print(f"[red]Error:[/red] {config.redact(str(exc), self.ws.api_key)}")
                    continue
            answer = result.answer or f"[Error] {result.error}"
            self.console.print(Markdown(answer))
            self.console.print(
                f"[dim]tier={result.tier} | in={result.input_tokens} out={result.output_tokens} "
                f"| iter={result.rlm_iterations} | {result.elapsed_seconds:.1f}s[/dim]"
            )
