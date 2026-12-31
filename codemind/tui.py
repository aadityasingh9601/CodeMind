"""Interactive TUI REPL using Rich + Prompt Toolkit."""

from __future__ import annotations

from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.application import Application
from prompt_toolkit.application.current import get_app
from prompt_toolkit.auto_suggest import AutoSuggestFromHistory
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.filters import renderer_height_is_known
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding.key_bindings import KeyBindings
from prompt_toolkit.layout import ConditionalContainer, Dimension, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.widgets import Box, Label, RadioList
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from codemind import config, db, paths, session_store

COMMANDS = [
    "/help", "/connect", "/new", "/sessions", "/resume", "/rename", "/model",
    "/index", "/usage", "/config", "/quit", "/exit",
]

CUSTOM_MODEL = "__custom__"
CANCEL = "__cancel__"


class _ClickableRadioList(RadioList):
    def _get_text_fragments(self):
        fragments = super()._get_text_fragments()
        result = []
        for frag in fragments:
            if len(frag) == 3 and callable(frag[2]):
                handler = frag[2]

                def _wrapped(mouse_event, _orig=handler):
                    _orig(mouse_event)
                    if mouse_event.event_type == MouseEventType.MOUSE_UP:
                        app = get_app()
                        if app.is_running:
                            app.exit(result=self.current_value)

                result.append((frag[0], frag[1], _wrapped))
            else:
                result.append(frag)
        return result


def choice(
    message: str,
    options: list[tuple[str, str]],
    default: str | None = None,
    bottom_toolbar: str | None = None,
    input=None,
    output=None,
) -> str | None:
    radio_list = _ClickableRadioList(
        values=options,
        default=default,
        select_on_focus=True,
        open_character="",
        select_character=">",
        close_character="",
        show_cursor=False,
        show_numbers=True,
        show_scrollbar=False,
        container_style="class:input-selection",
        default_style="class:option",
        selected_style="",
        checked_style="class:selected-option",
        number_style="class:number",
    )
    children = [
        Box(Label(text=message, dont_extend_height=True), padding_left=1, padding_right=1),
        Box(radio_list, padding_left=3, padding_right=1),
    ]
    show_toolbar = bottom_toolbar is not None
    if show_toolbar:
        toolbar = ConditionalContainer(
            Window(
                FormattedTextControl(
                    lambda: bottom_toolbar or "", style="class:bottom-toolbar.text"
                ),
                style="class:bottom-toolbar",
                dont_extend_height=True,
                height=Dimension(min=1),
            ),
            filter=renderer_height_is_known,
        )
        children.extend([Window(), toolbar])

    kb = KeyBindings()

    @kb.add("enter", eager=True)
    def _accept(event) -> None:
        event.app.exit(result=radio_list.current_value)

    @kb.add("escape", eager=True)
    @kb.add("c-c", eager=True)
    @kb.add("c-d", eager=True)
    def _cancel(event) -> None:
        event.app.exit(result=None)

    return Application(
        layout=Layout(HSplit(children), focused_element=radio_list),
        full_screen=False,
        mouse_support=True,
        key_bindings=kb,
        input=input,
        output=output,
        style=Style.from_dict(
            {
                "selected-option": "bold",
                "bottom-toolbar": "bg:#333333 #ffffff",
            }
        ),
    ).run()


class TUI:
    def __init__(self, cfg: config.Config, root: str | None = None, ws: session_store.Workspace | None = None, db_path: Path | None = None):
        self.cfg = cfg
        self.root = root or (ws.repo.root if ws else str(Path.cwd()))
        self.ws = ws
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
        if not self.ws:
            return "(no session)"
        row = db.get_session(self.ws.session_id, db_path=self.db_path)
        return row["title"] if row else self.ws.session_id

    def header(self) -> None:
        provider = config.provider_spec(self.cfg.provider)["name"]
        key = config.key_source(self.cfg.provider)
        if self.ws:
            info = self.ws.repo
            head = (info.head_sha or "no git")[:8]
            title = self._session_title()
            body = (
                f"[bold cyan]{info.name}[/bold cyan]  [dim]{info.root}[/dim]\n"
                f"head: [green]{head}[/green] | files: {len(self.ws.index['file_tree'])} | "
                f"session: [yellow]{title}[/yellow] [dim]({self.ws.session_id})[/dim]\n"
                f"provider: [magenta]{provider}[/magenta] | model: {self.cfg.model} | key: {key}"
            )
        else:
            body = (
                f"[bold cyan]{Path(self.root).name}[/bold cyan]  [dim]{self.root}[/dim]\n"
                f"provider: [magenta]{provider}[/magenta] | model: {self.cfg.model} | key: {key}\n"
                "[yellow]No active session.[/yellow] Type /connect to set provider/model/API key."
            )
        self.console.print(Panel(body, title="codemind", border_style="cyan"))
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
            f"api key: {config.key_source(self.cfg.provider)}\n"
            f"sandbox: {config.SECURITY_POLICY}\n"
            f"max_iterations: {self.cfg.max_iterations} | max_timeout: {self.cfg.max_timeout}s | "
            f"max_budget: {self.cfg.max_budget}\n"
            f"data dir: {paths.data_dir()}\n"
            f"config: {paths.config_file()}"
        )

    def _update_model(self, model: str) -> None:
        old_model = self.cfg.model
        self.cfg.model = model.strip()
        config.save_config(self.cfg)
        if self.ws and self.cfg.model != old_model:
            try:
                session_store.rebuild_for_model(self.ws, self.cfg)
            except Exception as e:
                self.console.print(f"[yellow]Model saved, but could not rebuild this session: {config.redact(str(e), self.ws.api_key)}[/yellow]")
                self.console.print("[dim]Start a new session with /new or restart to use it in the RLM tier.[/dim]")
                return
        self.console.print(f"[green]Model set to {self.cfg.model}[/green]")

    def _pick_model(self) -> None:
        spec = config.provider_spec(self.cfg.provider)
        models = list(spec.get("models", []))
        if self.cfg.model not in models:
            models.insert(0, self.cfg.model)
        options = []
        for m in models:
            label = f"{m}  [current]" if m == self.cfg.model else m
            options.append((m, label))
        options.append((CUSTOM_MODEL, "Enter a custom model name..."))
        options.append((CANCEL, "Cancel"))
        try:
            selected = choice(
                message=f"Select a model ({spec['name']}):",
                options=options,
                default=self.cfg.model,
                bottom_toolbar="Up/Down or click to select  •  Enter to confirm  •  Esc to cancel",
            )
        except (KeyboardInterrupt, EOFError):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if not selected or selected == CANCEL:
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if selected == CUSTOM_MODEL:
            try:
                custom = self.prompt.prompt("Model ID: ").strip()
            except (KeyboardInterrupt, EOFError):
                self.console.print("[dim]Cancelled.[/dim]")
                return
            if custom:
                self._update_model(custom)
            return
        self._update_model(selected)

    def _prompt_secret(self, prompt_text: str) -> str | None:
        # Avoid adding secrets to prompt history.
        session: PromptSession = PromptSession()
        try:
            value = session.prompt(prompt_text, is_password=True)
        except (KeyboardInterrupt, EOFError):
            return None
        value = value.strip()
        return value or None

    def _ensure_workspace(self, force_reindex: bool = False) -> bool:
        api_key = config.resolve_api_key(self.cfg.provider)
        if not api_key:
            self.console.print(
                f"[red]No API key found for {config.provider_spec(self.cfg.provider)['name']}.[/red] "
                "Use /connect to set a provider, model, and API key."
            )
            return False
        try:
            if self.ws is None:
                self.ws = session_store.bootstrap(
                    self.root, self.cfg, api_key,
                    force_reindex=force_reindex, db_path=self.db_path,
                )
            elif force_reindex:
                session_store.close(self.ws)
                self.ws = session_store.bootstrap(
                    self.ws.repo.root, self.cfg, api_key,
                    force_reindex=True, session_id=self.ws.session_id, db_path=self.db_path,
                )
            return True
        except Exception as e:
            self.console.print(f"[red]{config.redact(str(e), api_key)}[/red]")
            return False

    def _connect_flow(self) -> None:
        provider_options = []
        for pid, spec in config.PROVIDERS.items():
            label = spec["name"]
            if pid == self.cfg.provider:
                label += "  [current]"
            provider_options.append((pid, label))
        provider_options.append((CANCEL, "Cancel"))
        try:
            provider = choice(
                message="Select a provider:",
                options=provider_options,
                default=self.cfg.provider,
                bottom_toolbar="Up/Down or click to select  •  Enter to confirm  •  Esc to cancel",
            )
        except (KeyboardInterrupt, EOFError):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if not provider or provider == CANCEL:
            self.console.print("[dim]Cancelled.[/dim]")
            return

        spec = config.provider_spec(provider)
        models = list(spec["models"])
        default_model = self.cfg.model if self.cfg.provider == provider and self.cfg.model in models else spec["default_model"]
        model_options = [(m, f"{m}  [default]" if m == spec["default_model"] else m) for m in models]
        model_options.append((CUSTOM_MODEL, "Enter a custom model name..."))
        model_options.append((CANCEL, "Cancel"))
        try:
            model = choice(
                message=f"Select a model ({spec['name']}):",
                options=model_options,
                default=default_model,
                bottom_toolbar="Up/Down or click to select  •  Enter to confirm  •  Esc to cancel",
            )
        except (KeyboardInterrupt, EOFError):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if not model or model == CANCEL:
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if model == CUSTOM_MODEL:
            try:
                model = self.prompt.prompt("Model ID: ").strip()
            except (KeyboardInterrupt, EOFError):
                self.console.print("[dim]Cancelled.[/dim]")
                return
            if not model:
                self.console.print("[dim]Cancelled.[/dim]")
                return

        existing = config.resolve_api_key(provider)
        self.console.print(f"[bold]{spec['name']} API key[/bold]")
        self.console.print(f"Get a key: [link={spec['key_url']}]{spec['key_url']}[/link]")
        if existing:
            self.console.print("[dim]A key is already configured (env/keyring/local). Press Enter to keep it, or paste a new key to replace it.[/dim]")
        api_key = self._prompt_secret(f"{spec['name']} API key: ")
        if api_key is None and existing:
            api_key = existing
        elif api_key is None:
            self.console.print("[dim]Cancelled.[/dim]")
            return
        else:
            try:
                where = config.store_api_key(api_key, provider)
            except Exception as e:
                self.console.print(f"[red]Could not store key: {config.redact(str(e), api_key)}[/red]")
                return
            self.console.print(f"[green]API key stored ({where}).[/green]")
            if where.startswith("file:"):
                self.console.print("[yellow]No OS keyring backend found; stored in a chmod-600 local file.[/yellow]")

        old_provider = self.cfg.provider
        old_model = self.cfg.model
        self.cfg.provider = provider
        self.cfg.model = model
        config.save_config(self.cfg)
        if self.ws and self.ws.router_ctx:
            self.ws.router_ctx.cfg = self.cfg
            self.ws.router_ctx.api_key = api_key
        self.console.print(f"[green]Connected:[/green] {spec['name']} / {model}")

        # Recreate workspace when provider/model changes or no workspace exists.
        needs_new = self.ws is None or old_provider != provider or old_model != model
        if needs_new:
            if self.ws:
                session_store.close(self.ws)
                self.ws = None
            if not self._ensure_workspace():
                return
            self.console.print(f"[green]Session ready:[/green] {self._session_title()} [dim]({self.ws.session_id})[/dim]")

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
        options.append((CANCEL, "Cancel"))
        try:
            selected = choice(
                message="Select a session to resume:",
                options=options,
                default=self.ws.session_id,
                bottom_toolbar="Up/Down or click to select  •  Enter to resume  •  Esc to cancel",
            )
        except (KeyboardInterrupt, EOFError):
            self.console.print("[dim]Cancelled.[/dim]")
            return
        if not selected or selected == CANCEL or selected == self.ws.session_id:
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
                "/connect               connect provider, pick model, and set API key\n"
                "/new                   start a new session in this repo\n"
                "/sessions              pick and resume a session (arrow keys + Enter)\n"
                "/resume <id>           resume a session by id\n"
                "/rename <name>         rename the current session\n"
                "/model                 pick a model from a dropdown\n"
                "/model <name>          set a model directly\n"
                "/index                 rebuild codebase_lightweight.json\n"
                "/usage                 per-query and session token usage\n"
                "/config                show config\n"
                "/quit                  exit"
            )
        elif cmd == "/connect":
            self._connect_flow()
        elif cmd == "/new":
            if not self._ensure_workspace():
                return False
            session_store.close(self.ws)
            self.ws = session_store.bootstrap(
                self.ws.repo.root, self.cfg, config.resolve_api_key(self.cfg.provider),
                db_path=self.db_path,
            )
            self.console.print(f"[green]New session:[/green] {self._session_title()} [dim]({self.ws.session_id})[/dim]")
        elif cmd == "/sessions":
            if not self.ws:
                self.console.print("[dim]No active session. Use /connect then /new (or ask a question).[/dim]")
            else:
                self._pick_session()
        elif cmd == "/resume":
            if not self.ws and not arg:
                self.console.print("[dim]No active session. Use /resume <id> or /connect first.[/dim]")
            elif not arg:
                self._pick_session()
            else:
                try:
                    if self.ws:
                        session_store.close(self.ws)
                    api_key = config.resolve_api_key(self.cfg.provider)
                    if not api_key:
                        self.console.print("[red]No API key configured. Use /connect first.[/red]")
                        return False
                    self.ws = session_store.bootstrap(
                        self.root, self.cfg, api_key, session_id=arg, db_path=self.db_path,
                    )
                    self.console.print(f"[green]Resumed:[/green] {self._session_title()} [dim]({self.ws.session_id})[/dim]")
                    self._render_history()
                except (LookupError, ValueError, FileNotFoundError) as e:
                    self.console.print(f"[red]{config.redact(str(e))}[/red]")
        elif cmd == "/rename":
            if not self.ws:
                self.console.print("[dim]No active session to rename.[/dim]")
            elif not arg:
                self.console.print("[red]Usage: /rename <new session name>[/red]")
            else:
                db.rename_session(self.ws.session_id, arg, db_path=self.db_path)
                self.console.print(f"[green]Renamed session to:[/green] {arg}")
        elif cmd == "/index":
            if not self._ensure_workspace():
                return False
            try:
                changed = session_store.refresh_index(self.ws, force=True, db_path=self.db_path)
            except Exception as e:
                self.console.print(f"[red]{config.redact(str(e), self.ws.api_key)}[/red]")
                return False
            state = "updated" if changed else "rebuilt"
            self.console.print(f"[green]Index {state}: {len(self.ws.index['file_tree'])} files[/green]")
        elif cmd == "/usage":
            if not self.ws:
                self.console.print("[dim]No active session.[/dim]")
            else:
                self._usage_table()
        elif cmd == "/model":
            if arg:
                self._update_model(arg)
            else:
                self._pick_model()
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
            if not self.ws and not self._ensure_workspace():
                continue
            with self.console.status("[cyan]Thinking...[/cyan]", spinner="dots"):
                try:
                    result = session_store.ask(self.ws, line, db_path=self.db_path)
                except Exception as exc:
                    self.console.print(f"[red]Error:[/red] {config.redact(str(exc), self.ws.api_key if self.ws else None)}")
                    continue
            answer = result.answer or f"[Error] {result.error}"
            self.console.print(Markdown(answer))
            self.console.print(
                f"[dim]tier={result.tier} | in={result.input_tokens} out={result.output_tokens} "
                f"| iter={result.rlm_iterations} | {result.elapsed_seconds:.1f}s[/dim]"
            )
