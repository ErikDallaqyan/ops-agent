import threading

from textual.app import App, ComposeResult
from textual.widgets import RichLog, Input
from textual.message import Message

from app.models import Srerun, ActionType
from app.orchestrator.interpreter import interpret
from app.orchestrator.executor import execute
from app.prompts import INTERPRETER_SYSTEM_PROMPT, ANALYZER_SYSTEM_PROMPT
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run

DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"


class TuiApp(App):
    TITLE = "itsm-agent"
    BINDINGS = []

    class ReEnable(Message):
        pass

    def __init__(self) -> None:
        super().__init__()
        self._history: list[dict] = []
        self._history_lock = threading.Lock()

    CSS = """
    Screen {
        layout: vertical;
    }
    RichLog {
        height: 1fr;
    }
    Input {
        dock: bottom;
    }
    """

    def compose(self) -> ComposeResult:
        yield RichLog(id="log", highlight=True, markup=True)
        yield Input(id="input", placeholder="<command> | core: | help | exit")

    def on_mount(self) -> None:
        log = self.query_one("#log", RichLog)
        self.query_one("#input", Input).focus()
        log.write("[bold]itsm-agent[/bold]")
        log.write("")
        log.write("[bold]Commands:[/bold]")
        log.write("  <anything>         Run PC orchestration via LLM")
        log.write(f"  {CORE_PREFIX}              Run rblox + analyze")
        log.write("  prompt             Show LLM prompts")
        log.write("  help               Show this")
        log.write("  exit               Quit")
        log.write("")

    def on_tui_app_re_enable(self, event: ReEnable) -> None:
        inp = self.query_one("#input", Input)
        inp.disabled = False
        inp.focus()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        input_widget = self.query_one("#input", Input)
        input_widget.value = ""

        if not line:
            return

        log = self.query_one("#log", RichLog)
        log.write(f"> {line}")

        if line == "exit":
            self.exit()
        elif line == "prompt":
            log.write("[bold]INTERPRETER SYSTEM PROMPT:[/bold]")
            log.write(INTERPRETER_SYSTEM_PROMPT)
            log.write("[bold]ANALYZER SYSTEM PROMPT:[/bold]")
            log.write(ANALYZER_SYSTEM_PROMPT)
        elif line == "help":
            log.write("  <command>        PC control")
            log.write(f"  {CORE_PREFIX}            Run rblox + analyze")
            log.write("  help             This")
            log.write("  exit             Quit")
        elif line.startswith(DEMO_PREFIX):
            log.write("[dim]Processing...[/dim]")
            input_widget.disabled = True
            input_widget.focus()
            threading.Thread(target=self._handle_demo, args=(line, log, self._history), daemon=True).start()
        elif line.startswith(CORE_PREFIX):
            log.write("[dim]Processing...[/dim]")
            input_widget.disabled = True
            input_widget.focus()
            threading.Thread(target=self._handle_core, args=(log,), daemon=True).start()
        else:
            log.write("[dim]Processing...[/dim]")
            input_widget.disabled = True
            input_widget.focus()
            threading.Thread(target=self._handle_demo, args=(f"{DEMO_PREFIX} {line}", log, self._history), daemon=True).start()

    def _handle_demo(self, command: str, log: RichLog, history: list[dict]) -> None:
        try:
            self._run_demo(command, log, history)
        except Exception as e:
            self.call_from_thread(log.write, f"[bold red]CRASHED:[/bold red] {e}")
        finally:
            self.post_message(self.ReEnable())

    def _run_demo(self, command: str, log: RichLog, history: list[dict]) -> None:
        original_cmd = command[len(DEMO_PREFIX):].strip()
        max_retries = 3

        for attempt in range(max_retries):
            cmd = original_cmd if attempt == 0 else (
                f"The original command was: '{original_cmd}'. "
                f"The following actions failed: {errors}. "
                "Please suggest corrected or alternative actions."
            )
            with self._history_lock:
                result = interpret(cmd, history)

            if not result.success:
                self.call_from_thread(log.write, f"[bold red]FAILED:[/bold red] {result.error}")
                return

            with self._history_lock:
                if result.raw_response:
                    history.append({"role": "user", "content": cmd})
                    history.append({"role": "assistant", "content": result.raw_response})

            for action in result.actions:
                if action.type == ActionType.CHAT:
                    self.call_from_thread(log.write, f"[bold white]{action.target}[/bold white]")

            successes, errors = execute(result)

            for s in successes:
                if s.startswith("calc:"):
                    continue
                display = s.split(": ", 1)[-1] if ": " in s else s
                lines = display.split("\n")
                if len(lines) > 20:
                    display = "\n".join(lines[:20]) + f"\n[dim]... {len(lines) - 20} more lines[/dim]"
                if len(display) > 1000:
                    display = display[:1000] + "..."
                self.call_from_thread(log.write, f"[bold green]{display}[/bold green]")

            with self._history_lock:
                result_parts = []
                if successes:
                    result_parts.extend(successes)
                if errors:
                    result_parts.append(f"ERRORS: {'; '.join(errors)}")
                if result_parts:
                    history.append({"role": "system", "content": "\n".join(result_parts)})

            if not result.actions and not errors and result.raw_response:
                raw = result.raw_response.strip()
                if raw.startswith("{") or raw.startswith("["):
                    pass
                else:
                    self.call_from_thread(log.write, f"[bold white]{raw}[/bold white]")

            for err in errors:
                self.call_from_thread(log.write, f"[bold red]FAILED:[/bold red] {err}")

            if not errors:
                return
            if attempt < max_retries - 1:
                self.call_from_thread(log.write, f"[yellow]Retry {attempt + 1}/{max_retries - 1}[/yellow]")

        self.call_from_thread(log.write, f"[red]Could not complete after {max_retries} attempts.[/red]")

    def _handle_core(self, log: RichLog) -> None:
        try:
            self._run_core(log)
        except Exception as e:
            self.call_from_thread(log.write, f"[bold red]CRASHED:[/bold red] {e}")
        finally:
            self.post_message(self.ReEnable())

    def _run_core(self, log: RichLog) -> None:
        self.call_from_thread(log.write, "[yellow]Running rblox...[/yellow]")

        run = run_rblox()
        self.call_from_thread(log.write, f"rblox finished (exit={run.return_code}, {run.duration_seconds:.1f}s)")

        analysis = analyze(run)
        srerun = Srerun(run=run, analysis=analysis)
        path = log_run(srerun)
        self.call_from_thread(log.write, f"Logged to: {path}")

        if analysis:
            self.call_from_thread(log.write, f"Summary: {analysis.summary}")
            if analysis.failed_tests:
                self.call_from_thread(log.write, f"[red]Failed: {', '.join(analysis.failed_tests)}[/red]")
            if analysis.failure_reasons:
                self.call_from_thread(log.write, f"[red]Reasons: {', '.join(analysis.failure_reasons)}[/red]")
            if analysis.investigation_steps:
                self.call_from_thread(log.write, f"[yellow]Investigate: {', '.join(analysis.investigation_steps)}[/yellow]")
            self.call_from_thread(log.write, f"Passed: {'[green]Yes[/green]' if analysis.passed else '[red]No[/red]'}")
        else:
            self.call_from_thread(log.write, "[red]Analysis failed or returned no data.[/red]")


def run_tui() -> None:
    TuiApp().run(mouse=False)
