from textual.app import App, ComposeResult
from textual.widgets import Header, RichLog, Input, LoadingIndicator

from app.models import Srerun, ActionType
from app.orchestrator.interpreter import interpret
from app.orchestrator.executor import execute
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run

DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"


class TuiApp(App):
    TITLE = "PC Orchestration & SRE Test Analyzer"
    CSS = """
    Screen {
        layout: vertical;
    }
    RichLog {
        height: 1fr;
        border: solid $primary;
    }
    Input {
        dock: bottom;
        margin: 0 1;
    }
    LoadingIndicator {
        dock: bottom;
        height: 1;
        display: none;
    }
    """

    def compose(self) -> ComposeResult:
        yield Header()
        yield RichLog(id="log", highlight=True, markup=True)
        yield LoadingIndicator(id="loading")
        yield Input(id="input", placeholder="<command> | core: | help | exit")

    def on_mount(self) -> None:
        log = self.query_one("#log", RichLog)
        log.write("[bold]PC Orchestration & SRE Test Analyzer[/bold]")
        log.write("Type a command for PC control, [bold]core:[/bold] to run rblox, [bold]help[/bold], or [bold]exit[/bold].")
        log.write("")

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        input_widget = self.query_one("#input", Input)
        input_widget.value = ""
        log = self.query_one("#log", RichLog)

        if not line:
            return

        log.write(f"[bold white]> {line}[/bold white]")

        if line == "exit":
            self.exit()
        elif line == "help":
            log.write("[bold]Commands:[/bold]")
            log.write(f"  <command>              PC orchestration (e.g. 'open notepad')")
            log.write(f"  {CORE_PREFIX}              Run rblox and analyze")
            log.write(f"  help               Show this")
            log.write(f"  exit               Quit")
            log.write("")
        elif line.startswith(DEMO_PREFIX):
            self._handle_demo(line, log)
        elif line.startswith(CORE_PREFIX):
            self._handle_core(log)
        else:
            self._handle_demo(f"{DEMO_PREFIX} {line}", log)

    def _show_loading(self) -> None:
        loading = self.query_one("#loading", LoadingIndicator)
        loading.styles.display = "block"

    def _hide_loading(self) -> None:
        loading = self.query_one("#loading", LoadingIndicator)
        loading.styles.display = "none"

    def _handle_demo(self, command: str, log: RichLog) -> None:
        cmd = command[len(DEMO_PREFIX):].strip()

        self._show_loading()
        result = interpret(cmd)
        self._hide_loading()

        if not result.success:
            log.write(f"[red]{result.error}[/red]")
            log.write("")
            return

        for action in result.actions:
            if action.type == ActionType.CHAT:
                log.write(action.target)
            else:
                log.write(f"[dim]{action.type.value}: {action.target}[/dim]")

        successes, errors = execute(result)
        for s in successes:
            log.write(f"[green]{s}[/green]")
        for err in errors:
            log.write(f"[red]Failed: {err}[/red]")
        log.write("")

    def _handle_core(self, log: RichLog) -> None:
        log.write("[yellow]Running rblox...[/yellow]")

        run = run_rblox()
        log.write(f"rblox finished (exit={run.return_code}, {run.duration_seconds:.1f}s)")

        self._show_loading()
        analysis = analyze(run)
        self._hide_loading()
        srerun = Srerun(run=run, analysis=analysis)
        path = log_run(srerun)
        log.write(f"Logged to: {path}")
        log.write("")

        if analysis:
            log.write("[bold]Analysis:[/bold]")
            log.write(f"  Summary: {analysis.summary}")
            if analysis.failed_tests:
                log.write(f"  [red]Failed tests:[/red]")
                for t in analysis.failed_tests:
                    log.write(f"    - {t}")
            if analysis.failure_reasons:
                log.write(f"  [red]Reasons:[/red]")
                for r in analysis.failure_reasons:
                    log.write(f"    - {r}")
            if analysis.investigation_steps:
                log.write(f"  [yellow]Investigate:[/yellow]")
                for s in analysis.investigation_steps:
                    log.write(f"    - {s}")
            verdict = "[green]Yes[/green]" if analysis.passed else "[red]No[/red]"
            log.write(f"  Passed: {verdict}")
        else:
            log.write("[red]Analysis failed or returned no data.[/red]")
        log.write("")


def run_tui() -> None:
    TuiApp().run()
