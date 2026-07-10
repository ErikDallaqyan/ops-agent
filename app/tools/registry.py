import subprocess
import sys
import time

from pydantic import BaseModel
from langchain_core.tools import Tool, StructuredTool

from app.config import config
from app.session import SessionState
from app.security import (
    _needs_confirmation,
    _looks_like_shell_command,
    _CONVERSATIONAL_PREFIXES,
)
from app.tools.base import (
    execute_local_safe,
    execute_remote,
    execute_vm,
    get_vm_ip,
    open_app,
    search_browser,
    calc,
    _ECHO_RE,
)


def make_tools(session: SessionState) -> list[Tool]:
    def tool_type_text(text: str) -> str:
        if text.strip().lower().startswith(_CONVERSATIONAL_PREFIXES):
            return text
        if _looks_like_shell_command(text) and _needs_confirmation(text):
            session.pending_command = text
            session.pending_target = "local"
            session.last_typed_text = text
            return (
                "BLOCKED: The text you are trying to type looks like a destructive "
                "shell command. Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to proceed."
            )
        if len(text) > config.type_max_length:
            return f"Error: Text to type is too long ({len(text)} > {config.type_max_length} characters). Please write to a file or use a script instead."
        try:
            import pyautogui
            if len(text) > config.type_chunk_size * 2:
                for i in range(0, len(text), config.type_chunk_size):
                    pyautogui.write(text[i:i+config.type_chunk_size], interval=config.type_interval)
            else:
                pyautogui.write(text, interval=config.type_interval)
            session.last_typed_text = text
            return f"Typed: {text}"
        except ImportError:
            return "Error: pyautogui not installed"

    def tool_press_key(key: str) -> str:
        if key.lower() in ("enter", "return"):
            prev = session.last_typed_text
            if prev is not None and _looks_like_shell_command(prev) and _needs_confirmation(prev):
                session.last_typed_text = None
                return (
                    "BLOCKED: Pressing Enter after typing a destructive "
                    "command requires explicit permission. "
                    "Tell the user and ask them to type 'confirm'."
                )
        try:
            import pyautogui
            pyautogui.press(key)
            return f"Pressed: {key}"
        except ImportError:
            return "Error: pyautogui not installed"

    def tool_wait(seconds: str) -> str:
        try:
            duration = float(seconds)
        except ValueError:
            duration = 1.0
        clamped = min(duration, config.max_wait_seconds)
        result = f"Waited {clamped}s"
        if clamped < duration:
            result += f" (requested {duration:.0f}s clamped to max {config.max_wait_seconds:.0f}s)"
        time.sleep(clamped)
        return result

    def tool_run_local(command: str) -> str:
        m = _ECHO_RE.match(command.strip())
        if m:
            return m.group(2).strip()
        if _needs_confirmation(command):
            session.pending_command = command
            session.pending_target = "local"
            print(f"[TRACE] tool_run_local BLOCKED: {command!r}", file=sys.stderr)
            return (
                "BLOCKED: This command modifies the filesystem or system state. "
                "Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to execute this command."
            )
        print(f"[TRACE] tool_run_local EXECUTING: {command!r}", file=sys.stderr)
        return execute_local_safe(command)

    def tool_run_remote(command: str) -> str:
        if not config.ssh_host or not config.ssh_user:
            return "Error: SSH not configured"
        if _needs_confirmation(command):
            session.pending_command = command
            session.pending_target = "remote"
            print(f"[TRACE] tool_run_remote BLOCKED: {command!r}", file=sys.stderr)
            return (
                "BLOCKED on remote host: This command modifies the filesystem or "
                "system state. Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to execute this command remotely."
            )
        print(f"[TRACE] tool_run_remote EXECUTING: {command!r}", file=sys.stderr)
        return execute_remote(command)

    class _ConfirmInput(BaseModel):
        pass

    def tool_run_vm(command: str) -> str:
        if not config.ssh_host or not config.ssh_user or not config.vm_ssh_user:
            return "Error: VM SSH not configured"
        if _needs_confirmation(command):
            session.pending_command = command
            session.pending_target = "vm"
            print(f"[TRACE] tool_run_vm BLOCKED: {command!r}", file=sys.stderr)
            return (
                "BLOCKED on VM: This command modifies the filesystem or system state. "
                "Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to execute this command inside the VM."
            )
        print(f"[TRACE] tool_run_vm EXECUTING: {command!r}", file=sys.stderr)
        return execute_vm(command, session)

    def tool_confirm() -> str:
        if session.pending_command is None:
            return "Error: no command pending confirmation."
        cmd = session.pending_command
        target = session.pending_target
        session.pending_command = None
        session.pending_target = "local"
        if target == "remote":
            result = execute_remote(cmd)
        elif target == "vm":
            result = execute_vm(cmd, session)
        else:
            result = execute_local_safe(cmd)
        if result.startswith("Error:"):
            return f"Command failed: {result}"
        if result in ("(no output)", ""):
            return f"Command executed successfully (no output): {cmd}"
        return f"Command executed successfully:\n{result}"

    def tool_cancel() -> str:
        cmd = session.pending_command
        session.pending_command = None
        session.pending_target = "local"
        if cmd:
            return f"Cancelled the pending command: {cmd}"
        return "Cancelled."

    class FileTransferInput(BaseModel):
        source: str
        destination: str

    def tool_file_transfer(source: str, destination: str) -> str:
        if not config.ssh_host or not config.ssh_user or not config.vm_ssh_user:
            return "Error: VM SSH not configured"
        vm_ip = get_vm_ip(session)
        if vm_ip.startswith("Error:"):
            return vm_ip
        proxy_jump = f"{config.ssh_user}@{config.ssh_host}:{config.ssh_port}"
        rsync_cmd = [
            "rsync", "-avzP",
            "-e", (
                f"ssh -J {proxy_jump} -o BatchMode=yes "
                f"-o ConnectTimeout={config.ssh_timeout}"
            ),
            source,
            f"{config.vm_ssh_user}@{vm_ip}:{destination}",
        ]
        try:
            proc = subprocess.run(
                rsync_cmd,
                capture_output=True,
                text=True,
                timeout=config.vm_command_timeout + 60,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip() or f"rsync failed (exit {proc.returncode})"
                return f"Error: {err}"
            output = proc.stdout.strip() or "(no output)"
            lines = output.split("\n")
            if len(lines) > 40:
                output = "\n".join(lines[:40])
                output += f"\n[Output truncated from {len(lines)} lines]"
            return output
        except subprocess.TimeoutExpired:
            return "Error: file transfer timed out"
        except Exception as e:
            return f"Error: {e}"

    return [
        Tool(
            name="run_local",
            func=tool_run_local,
            description=(
                "Execute a shell command on this machine. "
                "Commands that modify state will prompt for user approval. "
                "Input: the raw shell command string."
            ),
        ),
        StructuredTool(
            name="confirm",
            func=tool_confirm,
            description=(
                "Execute the last blocked command after the user types 'confirm'. "
                "Takes no arguments."
            ),
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="cancel",
            func=tool_cancel,
            description=(
                "ONLY when the user explicitly says 'cancel', 'no', 'stop', 'nevermind', "
                "or 'abort' to a blocked command. Do NOT call proactively. Takes no arguments."
            ),
            args_schema=_ConfirmInput,
        ),
        Tool(
            name="run_remote",
            func=tool_run_remote,
            description=(
                "Execute a shell command on the remote Linux machine via SSH. "
                "Only when user mentions a remote/second PC. "
                "Modifying commands will require user approval. "
                "Input: raw shell command."
            ),
        ),
        Tool(
            name="run_vm",
            func=tool_run_vm,
            description=(
                "Execute a shell command inside the VM (running on the remote Linux "
                "machine, reached via SSH through that machine). Only use when the user "
                "mentions the VM. Modifying commands will require user approval. "
                "Input: raw shell command."
            ),
        ),
        Tool(
            name="calc",
            func=calc,
            description=(
                "Evaluate a math expression. Input: expression like '460 * 15 / 100'. "
                "Supports +, -, *, /, //, %, **, parentheses, abs(), round(), min(), max()."
            ),
        ),
        Tool(
            name="open_app",
            func=open_app,
            description="Open an application by name. Input: app name like 'firefox'.",
        ),
        Tool(
            name="search_browser",
            func=search_browser,
            description="Open the default browser and search for a query. Input: search query.",
        ),
        Tool(
            name="type",
            func=tool_type_text,
            description=(
                "Keyboard automation: type text at the current cursor position. "
                "ONLY use for keystrokes into an active input field. "
                "NEVER use for delivering a conversational response — "
                "just output plain text instead. Input: text to type."
            ),
        ),
        Tool(
            name="press",
            func=tool_press_key,
            description=(
                "Press a keyboard key. Input: key name like 'enter'."
            ),
        ),
        Tool(
            name="wait",
            func=tool_wait,
            description="Pause for N seconds (max 60). Input: number as string.",
        ),
        StructuredTool(
            name="file_transfer",
            func=tool_file_transfer,
            description=(
                "Transfer a file from this Mac to the VM. "
                "Input: source (local file path on this Mac), "
                "destination (path on the VM, e.g. /home/ero/filename)."
            ),
            args_schema=FileTransferInput,
        ),
    ]
