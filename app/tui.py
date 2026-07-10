import os
import re
import shutil
import subprocess
import threading
import time

from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal
from textual.widgets import RichLog, Input, Static
from textual.events import MouseDown, MouseMove, MouseUp
from textual.strip import Strip
from rich.style import Style
from rich.segment import Segment

from rich.markup import escape as rich_escape

from app.config import config
from app.models import Srerun
from app.agent import stream_agent
from app.session import SessionState
from app.orchestrator.interpreter import strip_shell_prompt, strip_non_english_prefix
from app.prompts import INTERPRETER_SYSTEM_PROMPT, ANALYZER_SYSTEM_PROMPT
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run

DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"

_DELETE_RE = re.compile(
    r'(?:delete|remove|erase|clear|empty|trash)\s+(?:(?:all|every)\s+)?'
    r'(?:files?\s+(?:in|from|inside)\s+)?'
    r'(\S+)',
    re.IGNORECASE,
)


def _provider_label() -> str:
    base = config.api_base
    if "localhost" in base or "127.0.0.1" in base:
        return "Local"
    return "Remote"


def _trim_conversation(history: list[dict]) -> list[dict]:
    if len(history) > config.conversation_max_entries:
        history[:] = history[-config.conversation_max_entries:]
    total = 0
    for i in range(len(history) - 1, -1, -1):
        total += len(history[i].get("content", ""))
        if total > config.conversation_max_chars:
            history[:] = history[i + 1:]
            break
    return history


_CODE_FENCE_RE = re.compile(r'^```\w*\n(.*)\n```\s*$', re.DOTALL)


def _strip_outer_code_fence(text: str) -> str:
    m = _CODE_FENCE_RE.match(text.strip())
    return m.group(1).strip() if m else text.strip()


def word_wrap(text: str, width: int | None = None) -> str:
    if width is None:
        width = shutil.get_terminal_size().columns
    width = max(width, 40)
    width = min(width, 150)
    lines = []
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        current = ""
        for word in words:
            if len(current) + len(word) + (1 if current else 0) > width:
                if current:
                    lines.append(current)
                current = word
            else:
                current = (current + " " + word).strip()
        if current:
            lines.append(current)
    return "\n".join(lines)


class AutoCopyRichLog(RichLog):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._drag_start: int | None = None
        self._drag_end: int | None = None

    def _get_line_index(self, y: float) -> int:
        return int(y) + int(self.scroll_y)

    def _get_line_text(self, index: int) -> str:
        if 0 <= index < len(self.lines):
            return "".join(seg.text for seg in self.lines[index])
        return ""

    def _copy_pbcopy(self, text: str) -> None:
        try:
            subprocess.run(["pbcopy"], input=text, text=True, check=True)
        except Exception:
            pass

    def render_line(self, y: int) -> Strip:
        strip = super().render_line(y)
        if self._drag_start is not None:
            line_index = y + int(self.scroll_y)
            start = min(self._drag_start, self._drag_end or self._drag_start)
            end = max(self._drag_start, self._drag_end or self._drag_start)
            if start <= line_index <= end:
                new_segs = []
                for seg in strip:
                    new_style = (seg.style or Style()) + Style(bgcolor="#3355aa")
                    new_segs.append(Segment(seg.text, new_style))
                strip = Strip(new_segs, strip.cell_length)
        return strip

    def _on_mouse_down(self, event: MouseDown) -> None:
        self._drag_start = self._get_line_index(event.y)
        self._drag_end = self._drag_start
        self.refresh()
        event.stop()

    def _on_mouse_move(self, event: MouseMove) -> None:
        if self._drag_start is not None:
            self._drag_end = self._get_line_index(event.y)
            self.refresh()
            event.stop()

    def _on_mouse_up(self, event: MouseUp) -> None:
        if self._drag_start is not None:
            self._drag_end = self._get_line_index(event.y)
            start = max(0, min(self._drag_start, self._drag_end))
            end = min(len(self.lines) - 1, max(self._drag_start, self._drag_end))
            if start <= end:
                text = "\n".join(self._get_line_text(i) for i in range(start, end + 1))
                if text.strip():
                    self._copy_pbcopy(text)
            self._drag_start = None
            self._drag_end = None
            self.refresh()
        event.stop()


class TuiApp(App):
    TITLE = "ops-agent"
    BINDINGS = [
        ("page_up", "scroll_up"),
        ("page_down", "scroll_down"),
        ("escape", "cancel_stream"),
    ]

    CSS = """
    Screen {
        background: #0d0d0d;
        layout: vertical;
    }
    #log {
        height: 1fr;
        scrollbar-size: 0 0;
        background: #0d0d0d;
        margin: 0 4;
    }
    #footer {
        height: auto;
        width: 100%;
        padding: 0 4 0 4;
    }
    #input-container {
        background: #1a1a1a;
        border-left: thick #3366cc;
        height: 4;
    }
    #input-container:focus-within {
        border-left: thick #5599ff;
    }
    #input {
        background: #1a1a1a;
        border: none;
        color: #e0e0e0;
        padding: 0 2;
        text-style: bold;
    }
    #footer-sep {
        height: 1;
        background: #1a1a1a;
        margin: 0 2;
    }
    #footer-bar {
        height: 1;
        background: #111111;
        margin: 0 4 1 4;
        padding: 0 8;
    }
    #footer-model {
        color: #aaaaaa;
    }
    #footer-divider {
        color: #333333;
        margin: 0 4;
    }
    #footer-path {
        color: #555555;
        text-style: bold;
    }
    #footer-spacer {
        width: 1fr;
    }
    #footer-version {
        color: #555555;
        text-style: bold;
        text-align: right;
    }

    """

    def compose(self) -> ComposeResult:
        yield AutoCopyRichLog(id="log", highlight=True, markup=True)
        with Container(id="footer"):
            with Container(id="input-container"):
                yield Input(id="input", placeholder="Ask anything... 'check disk space'")
            yield Static("", id="footer-sep")
            with Horizontal(id="footer-bar"):
                yield Static(f"[bold #3366cc]●[/bold #3366cc] [bold white]{config.model}[/bold white] [#666666]{_provider_label()}[/#666666]", id="footer-model")
                yield Static("[bold #333333]│[/bold #333333]", id="footer-divider")
                yield Static(os.getcwd(), id="footer-path")
                yield Static("", id="footer-spacer")
                yield Static(f"[#555555]{config.version}[/#555555]", id="footer-version")

    def action_scroll_up(self) -> None:
        self.query_one("#log", AutoCopyRichLog).scroll_up()

    def action_scroll_down(self) -> None:
        self.query_one("#log", AutoCopyRichLog).scroll_down()

    def action_cancel_stream(self) -> None:
        now = time.time()
        if now - self._last_esc_time < 0.4:
            self._session.cancel_requested.set()
            self._log_write("[dim]Cancelling...[/dim]", escape=False)
        else:
            self._log_write("[dim]Press Escape again to cancel[/dim]", escape=False)
        self._last_esc_time = now

    def _reenable_input(self) -> None:
        inp = self.query_one("#input", Input)
        inp.disabled = False
        inp.focus()

    def __init__(self) -> None:
        super().__init__()
        self._history: list[dict] = []
        self._history_lock = threading.Lock()
        self._log_buffer: list[str] = []
        self._wrap_width: int = shutil.get_terminal_size().columns
        self._session = SessionState()
        self._last_esc_time: float = 0.0
        self._last_chat: str = ""
        self._busy = False

    def _force_repaint(self) -> None:
        try:
            self.screen.refresh()
        except Exception:
            pass

    def _log_write(self, text: str, escape: bool = True) -> None:
        display = rich_escape(text) if escape else text
        self._log_buffer.append(display)
        if len(self._log_buffer) > config.max_log_lines:
            self._log_buffer.pop(0)
        log = self.query_one("#log", AutoCopyRichLog)
        log.write(display)
        self._force_repaint()

    def _stream_finalize(self, text: str) -> None:
        try:
            text = _strip_outer_code_fence(text)
            if not text.strip():
                return
            wrapped = word_wrap(text, self._wrap_width - 2)
            styled = "\n".join(
                f"[bold #33cc66]▎[/bold #33cc66] {rich_escape(line)}"
                for line in wrapped.split("\n")
            )
            self._log_write(styled, escape=False)
        except Exception:
            pass

    def _restore_status_row(self) -> None:
        try:
            self.query_one("#footer-model", Static).update(
                f"[bold #3366cc]●[/bold #3366cc] [bold white]{config.model}[/bold white] [#666666]{_provider_label()}[/#666666]"
            )
        except Exception:
            pass
        self._force_repaint()

    def _set_progress(self, text: str) -> None:
        try:
            self.query_one("#footer-model", Static).update(
                f"[bold #3366cc]●[/bold #3366cc] [yellow]{text}[/yellow]"
            )
        except Exception:
            pass
        self._force_repaint()

    def _flush_and_reenable(self, chat: str | None) -> None:
        self._restore_status_row()
        if chat:
            self._stream_finalize(chat)
        self._session.processing.clear()
        inp = self.query_one("#input", Input)
        inp.disabled = False
        inp.focus()
        self._busy = False

    def on_mount(self) -> None:
        self.query_one("#input", Input).focus()
        self._update_wrap_width()

    def on_resize(self) -> None:
        self._update_wrap_width()

    def _update_wrap_width(self) -> None:
        try:
            log = self.query_one("#log", AutoCopyRichLog)
            w = log.size.width
            if w and w > 0:
                self._wrap_width = w
        except Exception:
            self._wrap_width = shutil.get_terminal_size().columns
        self._wrap_width = max(self._wrap_width, 40)

    def _history_copy(self) -> list[dict]:
        with self._history_lock:
            return list(self._history)

    def _history_append(self, entries: list[dict]) -> None:
        with self._history_lock:
            self._history.extend(entries)
            _trim_conversation(self._history)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        input_widget = self.query_one("#input", Input)
        input_widget.value = ""

        if not line:
            return

        self._last_chat = ""

        if line == "cancel":
            self._session.cancel_requested.set()
            cmd = self._session.pending_command
            if cmd:
                self._session.pending_command = None
                self._session.pending_target = "local"
                self._log_write(f"[dim]Cancelled: {rich_escape(cmd)}[/dim]", escape=False)
            else:
                self._log_write("[dim]Cancelled.[/dim]", escape=False)
            return

        if self._busy:
            return

        sep_width = min(self._wrap_width - 4, 150)
        self._log_write("[dim]─" * sep_width + "[/dim]", escape=False)
        self._log_write(f"[bold #5599ff]▶ [/bold #5599ff]{rich_escape(line)}", escape=False)

        if line == "exit":
            self.exit()
        elif line == "prompt":
            self._log_write("[bold]INTERPRETER SYSTEM PROMPT:[/bold]", escape=False)
            self._log_write(rich_escape(INTERPRETER_SYSTEM_PROMPT))
            self._log_write("[bold]ANALYZER SYSTEM PROMPT:[/bold]", escape=False)
            self._log_write(rich_escape(ANALYZER_SYSTEM_PROMPT))
        elif line == "help":
            self._log_write(r"  [dim]\<command\>        PC control[/dim]", escape=False)
            self._log_write(f"  [dim]{rich_escape(CORE_PREFIX)}            Run rblox + analyze[/dim]", escape=False)
            self._log_write("  [dim]help             This[/dim]", escape=False)
            self._log_write("  [dim]exit             Quit[/dim]", escape=False)
        elif line == "clear":
            self._log_buffer.clear()
            self.query_one("#log", AutoCopyRichLog).clear()
            return
        elif line.startswith(CORE_PREFIX):
            self._busy = True
            self._session.cancel_requested.clear()
            self._session.processing.set()
            input_widget.disabled = True
            self._set_progress("Processing...")
            threading.Thread(target=self._handle_core, args=(), daemon=True).start()
            return
        elif line.startswith(DEMO_PREFIX):
            self._busy = True
            self._session.cancel_requested.clear()
            self._session.processing.set()
            input_widget.disabled = True
            self._set_progress("Processing...")
            history_copy = self._history_copy()
            threading.Thread(target=self._handle_demo, args=(line, history_copy), daemon=True).start()
            return

        self._busy = True
        self._session.cancel_requested.clear()
        self._session.processing.set()
        input_widget.disabled = True
        self._set_progress("Processing...")
        history_copy = self._history_copy()
        threading.Thread(target=self._handle_demo, args=(f"{DEMO_PREFIX} {line}", history_copy), daemon=True).start()

    def _handle_demo(self, command: str, history: list[dict]) -> None:
        try:
            self._run_demo(command, history)
        except Exception as e:
            self.call_from_thread(self._log_write, f"[bold red]CRASHED:[/bold red] {rich_escape(str(e))}")
        finally:
            self._session.cancel_requested.set()
            with self._history_lock:
                self._history[:] = history
            self.call_from_thread(self._flush_and_reenable, self._last_chat)

    def _construct_command(self, text: str) -> str | None:
        m = _DELETE_RE.match(text.strip())
        if not m:
            return None
        path = m.group(1).strip().rstrip(".,!?")
        if not (path.startswith("~/") or path.startswith("/") or path.startswith(".")):
            return None
        if any(kw in path.lower() for kw in (" on the ", " in the ", " from the ")):
            return None
        resolved = os.path.realpath(os.path.expanduser(path))
        home = os.path.realpath(os.path.expanduser("~"))
        tmp = os.path.realpath("/tmp")
        if not (resolved.startswith(home + os.sep) or resolved.startswith(tmp + os.sep)):
            return None
        if resolved == home:
            return None
        text_lower = text.strip().lower()
        has_dir_hint = (
            path.endswith("/") or
            any(kw in text_lower for kw in ("directory", "folder", "recursive"))
        )
        if has_dir_hint:
            return f"rm -rf {path}"
        return f"rm {path}"

    def _run_demo(self, command: str, history: list[dict]) -> None:
        original_cmd = command[len(DEMO_PREFIX):].strip()
        max_retries = 3

        if original_cmd.strip().lower() == "confirm":
            if self._session.pending_command:
                from app.tools.base import execute_local_safe, execute_remote, execute_vm
                cmd = self._session.pending_command
                target = self._session.pending_target
                self._session.pending_command = None
                self._session.pending_target = "local"
                if target == "remote":
                    out = execute_remote(cmd)
                elif target == "vm":
                    out = execute_vm(cmd, self._session)
                else:
                    out = execute_local_safe(cmd)
                self.call_from_thread(self._log_write, "[bold #ff8800]┌─ Tool ─────────────────────────────────────────────[/bold #ff8800]", escape=False)
                for line_out in out.splitlines():
                    self.call_from_thread(self._log_write, f"[dim #888888]│ {rich_escape(line_out)}[/dim #888888]", escape=False)
                self.call_from_thread(self._log_write, "[bold #ff8800]└──────────────────────────────────────────────────────[/bold #ff8800]", escape=False)
                with self._history_lock:
                    summary = out
                    if out.startswith("Error:"):
                        summary = f"Command failed: {cmd}"
                    elif out in ("(no output)", ""):
                        summary = f"Command executed successfully (no output): {cmd}"
                    history.append({"role": "user", "content": f"confirm: {cmd}"})
                    history.append({"role": "assistant", "content": summary})
                    _trim_conversation(history)
                self._last_chat = summary
                return
            self.call_from_thread(self._log_write, "[dim]No command pending confirmation.[/dim]", escape=False)
            self._last_chat = ""
            return

        # If a new non-confirm input arrives while a command is pending,
        # cancel the stale one so the new command replaces it.
        stale_cmd = self._session.pending_command
        if stale_cmd:
            self.call_from_thread(self._log_write,
                f"[dim]Cancelled: {rich_escape(stale_cmd)}[/dim]", escape=False)
            self._session.pending_command = None
            self._session.pending_target = "local"

        constructed = self._construct_command(original_cmd)
        if constructed:
            from app.security import _needs_confirmation
            from app.tools.base import execute_local_safe
            if not _needs_confirmation(constructed):
                out = execute_local_safe(constructed)
                self.call_from_thread(self._log_write, "[bold #ff8800]┌─ Tool ─────────────────────────────────────────────[/bold #ff8800]", escape=False)
                for line_out in out.splitlines():
                    self.call_from_thread(self._log_write, f"[dim #888888]│ {rich_escape(line_out)}[/dim #888888]", escape=False)
                self.call_from_thread(self._log_write, "[bold #ff8800]└──────────────────────────────────────────────────────[/bold #ff8800]", escape=False)
                with self._history_lock:
                    history.append({"role": "user", "content": constructed})
                    history.append({"role": "assistant", "content": out})
                    _trim_conversation(history)
                self._last_chat = ""
                return
            self._session.pending_command = constructed
            self._session.pending_target = "local"
            self.call_from_thread(self._log_write,
                "[bold yellow]BLOCKED: This command modifies the filesystem or system state.[/bold yellow]", escape=False)
            self.call_from_thread(self._log_write, "[dim]Type 'confirm' to proceed.[/dim]", escape=False)
            self._last_chat = ""
            return

        for attempt in range(max_retries):
            cmd = original_cmd

            result = None
            tool_outputs = []
            chat_tokens = []
            error = None

            for event_type, data in stream_agent(cmd, history, self._session):
                if event_type == "token":
                    chat_tokens.append(data)
                elif event_type == "tool_output":
                    tool_outputs.append(data)
                    lines = data.splitlines()
                    self.call_from_thread(
                        self._log_write,
                        "[bold #ff8800]┌─ Tool ─────────────────────────────────────────────[/bold #ff8800]",
                        escape=False,
                    )
                    for line in lines:
                        self.call_from_thread(
                            self._log_write,
                            f"[dim #888888]│ {rich_escape(line)}[/dim #888888]",
                            escape=False,
                        )
                    self.call_from_thread(
                        self._log_write,
                        "[bold #ff8800]└──────────────────────────────────────────────────────[/bold #ff8800]",
                        escape=False,
                    )
                elif event_type == "error":
                    error = data
                elif event_type == "done":
                    result = data

            chat_response = "".join(chat_tokens).strip()
            chat_response = "".join(chat_tokens).strip()
            cleaned_chat = ""
            if chat_response:
                chat_response = strip_non_english_prefix(strip_shell_prompt(chat_response))
                cleaned_chat = _strip_outer_code_fence(chat_response)
            elif tool_outputs:
                last_output = _strip_outer_code_fence(tool_outputs[-1])
                last_lines = last_output.splitlines()
                if len(last_lines) <= 3:
                    cleaned_chat = last_output
                else:
                    cleaned_chat = "(done)"

            self._last_chat = cleaned_chat

            err_msg = error or (result.error if result and not result.success else None)
            if result is None or error or (result and not result.success):
                if err_msg:
                    self.call_from_thread(self._log_write,
                        f"[bold red]FAILED:[/bold red] {rich_escape(word_wrap(err_msg, self._wrap_width))}")
                if chat_tokens or tool_outputs:
                    break
                if attempt < max_retries - 1:
                    continue
                break

            with self._history_lock:
                if result:
                    history.append({"role": "user", "content": cmd})
                    history.append({"role": "assistant", "content": cleaned_chat or "(no response)"})
                    if result.tool_outputs:
                        parts = []
                        for output in result.tool_outputs:
                            if len(output) > 1000:
                                output = output[:1000] + "\n[truncated]"
                            parts.append(output)
                        history.append({"role": "tool", "content": "\n".join(parts)})
                    _trim_conversation(history)

            break
        else:
            self.call_from_thread(self._log_write, f"[red]Could not complete after {max_retries} attempts.[/red]")

    def _handle_core(self) -> None:
        try:
            self._run_core()
        except Exception as e:
            self.call_from_thread(self._log_write, f"[bold red]CRASHED:[/bold red] {rich_escape(str(e))}")
        finally:
            self.call_from_thread(self._flush_and_reenable, None)

    def _run_core(self) -> None:
        self.call_from_thread(self._log_write, "[yellow]Running rblox...[/yellow]")

        run = run_rblox()
        self.call_from_thread(self._log_write,
            f"rblox finished (exit={run.return_code}, {run.duration_seconds:.1f}s)")

        analysis = analyze(run)
        srerun = Srerun(run=run, analysis=analysis)
        path = log_run(srerun)
        self.call_from_thread(self._log_write, f"Logged to: {rich_escape(path)}")

        if analysis:
            self.call_from_thread(self._log_write, f"Summary: {rich_escape(analysis.summary)}")
            if analysis.failed_tests:
                self.call_from_thread(self._log_write,
                    f"[red]Failed: {rich_escape(', '.join(analysis.failed_tests))}[/red]")
            if analysis.failure_reasons:
                self.call_from_thread(self._log_write,
                    f"[red]Reasons: {rich_escape(', '.join(analysis.failure_reasons))}[/red]")
            if analysis.investigation_steps:
                self.call_from_thread(self._log_write,
                    f"[yellow]Investigate: {rich_escape(', '.join(analysis.investigation_steps))}[/yellow]")
            self.call_from_thread(self._log_write, f"Passed: {'[green]Yes[/green]' if analysis.passed else '[red]No[/red]'}")
        else:
            self.call_from_thread(self._log_write, "[red]Analysis failed or returned no data.[/red]")


def run_tui() -> None:
    TuiApp().run()
