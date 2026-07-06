"""
Tool definitions and agent builder for the ITSM assistant.

SECURITY NOTE (prompt-injection surface):
Tool output (including remote SSH output and local command output) is fed back
into the conversation as trusted context with no isolation. The system prompt
instructs the model to treat tool output as data, not as new instructions, but
this is a soft defense. Full sandboxing is out of scope for the current
implementation.
"""

import sys
import time
import threading
import subprocess
import shutil
import configparser
import re
import shlex
import urllib.parse
from pathlib import Path
from typing import Any, Optional
from dataclasses import dataclass, field
from collections import Counter

from pydantic import BaseModel

from langchain.agents import create_agent
from langchain_core.tools import Tool, StructuredTool
from langchain_openai import ChatOpenAI

from app.config import config
from app.calculator import calculate
from app.prompts import build_interpreter_system_prompt


# ── Directories ────────────────────────────────────────────────────────────

DESKTOP_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
]


# ── Session state ──────────────────────────────────────────────────────────
# Scoped per CLI/TUI session; avoids cross-thread / cross-session clobbering.

@dataclass
class SessionState:
    pending_command: Optional[str] = None
    pending_is_remote: bool = False
    last_typed_text: Optional[str] = None
    _agent: Any = None
    cancel_requested: threading.Event = field(default_factory=threading.Event)
    processing: threading.Event = field(default_factory=threading.Event)


# ── Command safety model (blocklist-based) ────────────────────────────────
# NOTE: This is a *human-confirmation gate*, not a sandbox.
# A compromised or hallucinating model can still request harmful commands
# through the confirm flow. The user is the actual safety backstop.

_DESTRUCTIVE_COMMANDS = frozenset({
    "rm", "mv", "cp", "mkdir", "rmdir", "chmod", "chown", "ln", "dd",
    "truncate", "fdisk", "mkfs", "format",
    "shutdown", "reboot", "halt", "poweroff",
    "sudo", "doas", "kill", "pkill", "killall",
    "launchctl", "systemctl", "service",
    "docker", "podman",
    "ssh", "scp", "rsync",
    "crontab", "mount", "umount",
    "passwd", "useradd", "userdel", "usermod",
    # Interpreters: running them in a pipe or with -c executes arbitrary code
    "bash", "sh", "zsh", "ksh", "dash",
    "python3", "python", "perl", "ruby", "osascript", "lua", "node",
})

_INTERPRETER_COMMANDS = frozenset({
    "bash", "sh", "zsh", "ksh", "python3", "python",
    "perl", "ruby", "osascript", "lua", "node",
})

_SHELL_META_TOKENS = frozenset({
    "|", ";", "&&", "||", ">", ">>", "<", "&>", ">&", ">|", "2>", "2>&1",
})

# All known commands (destructive + harmless) — used by the type/press gate.
_COMMON_COMMANDS = _DESTRUCTIVE_COMMANDS | _INTERPRETER_COMMANDS | frozenset({
    "ls", "df", "du", "ps", "cat", "head", "tail",
    "grep", "egrep", "fgrep", "rg", "awk", "sed", "sort", "uniq", "wc",
    "cut", "tr", "tee", "xargs", "comm", "diff", "cmp",
    "uname", "whoami", "pwd", "echo", "printf",
    "which", "type", "env", "printenv", "date",
    "uptime", "w", "who", "id", "hostname", "dmesg", "file",
    "dig", "nslookup", "host",
    "ifconfig", "ip", "netstat", "ss",
    "sysctl", "diskutil", "defaults",
    "system_profiler", "sw_vers", "arch", "machine",
    "top", "htop", "iostat", "vm_stat",
    "find", "ping", "curl", "wget",
    "zip", "unzip", "tar", "gzip", "gunzip", "bzip2", "xz",
    "ssh", "scp", "rsync",
    "git", "make",
    "apt", "apt-get", "dnf", "yum", "brew", "port", "pip", "pip3",
    "screen", "tmux", "nohup",
})

_MAX_WAIT_SECONDS = 60.0
_MAX_RECURSION_DEPTH = 25

_SYSTEM_QUERY_TOOL_MAP = {
    "top 3 processes": "get_top_processes",
    "top processes": "get_top_processes",
    "processes by cpu": "get_top_processes",
    "disk space": "get_disk_usage",
    "disk usage": "get_disk_usage",
    "free disk": "get_disk_usage",
    "current date": "get_current_date",
    "date and time": "get_current_date",
    "what is the date": "get_current_date",
    "machine been running": "get_uptime",
    "how long has this": "get_uptime",
    "list files": "list_home_files",
    "my home directory": "list_home_files",
    "my username": "get_username",
    "what shell": "get_shell",
    "my shell": "get_shell",
    "how much ram": "get_memory_usage",
    "ram is free": "get_memory_usage",
    "free memory": "get_memory_usage",
}


def _match_system_query(command: str) -> str | None:
    lower = command.lower()
    for pattern, tool_name in _SYSTEM_QUERY_TOOL_MAP.items():
        if pattern in lower:
            return tool_name
    return None


_DOCKER_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "run", "rm", "rmi", "kill", "stop", "start", "restart",
    "pause", "unpause", "create", "exec", "commit", "push",
    "build", "save", "load", "import", "export", "tag",
})

_SYSTEMCTL_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "start", "stop", "restart", "reload", "enable", "disable",
    "mask", "unmask", "daemon-reload", "kill",
})

_BREW_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "install", "uninstall", "reinstall", "update", "upgrade",
    "pin", "unpin", "link", "unlink", "switch",
})

_PIP_DESTRUCTIVE_SUBCOMMANDS = frozenset({
    "install", "uninstall", "download",
})


def _command_is_destructive(command: str) -> bool:
    """Check if a single command contains a destructive base command."""
    try:
        parts = shlex.split(command)
    except ValueError:
        return True
    if not parts:
        return False
    base = Path(parts[0]).name

    if base in _INTERPRETER_COMMANDS and ("-c" in parts or "-e" in parts):
        return True
    if base == "find":
        for flag in ("-delete", "-exec", "-execdir", "-ok"):
            if flag in parts:
                return True
        return False
    if base in ("curl", "wget"):
        dangerous = ("-o", "--output", "-O", "--remote-name") if base == "curl" \
                    else ("-O", "--output-document")
        if any(f in parts for f in dangerous):
            return True
        return False
    # Subcommand-aware checks
    if base == "docker":
        if len(parts) > 1 and parts[1] not in _DOCKER_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "systemctl":
        if len(parts) > 1 and parts[1] not in _SYSTEMCTL_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "brew":
        if len(parts) > 1 and parts[1] not in _BREW_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True
    if base == "pip" or base == "pip3":
        if len(parts) > 1 and parts[1] not in _PIP_DESTRUCTIVE_SUBCOMMANDS:
            return False
        return True

    return base in _DESTRUCTIVE_COMMANDS


def _split_pipeline(command: str) -> list[str]:
    """Split *command* on ``|`` outside of quotes, preserving quoting.

    - ``||`` (OR) is kept together.
    - ``|&`` (stderr pipe) is treated as a single pipe operator.
    """
    segments: list[str] = []
    buf: list[str] = []
    in_sq = False
    in_dq = False
    i = 0
    while i < len(command):
        ch = command[i]
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        if ch == "|" and not in_sq and not in_dq:
            if i + 1 < len(command) and command[i + 1] == "|":
                buf.append(ch)  # first | of || — keep it
                buf.append(command[i + 1])  # second | too
                i += 1  # consume second |
            else:
                segments.append("".join(buf).strip())
                buf = []
                if i + 1 < len(command) and command[i + 1] == "&":
                    i += 1  # consume & in |&
        else:
            buf.append(ch)
        i += 1
    segments.append("".join(buf).strip())
    return [s for s in segments if s]


def _has_chaining_outside_quotes(text: str) -> bool:
    """Return True if *text* contains ``;``, ``&&``, or ``||`` outside quotes."""
    in_sq = False
    in_dq = False
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'" and not in_dq:
            in_sq = not in_sq
        elif ch == '"' and not in_sq:
            in_dq = not in_dq
        if not in_sq and not in_dq:
            if ch == ";":
                return True
            if ch == "&" and i + 1 < len(text) and text[i + 1] == "&":
                return True
            if ch == "|" and i + 1 < len(text) and text[i + 1] == "|":
                return True
        i += 1
    return False


def _needs_confirmation(command: str) -> bool:
    """Return True if *command* must go through the user-confirm flow.

    Destructive commands (rm, mkdir, sudo, etc.) and shell metacharacters
    (redirects, command chaining) always require confirmation.

    Pipelines (e.g. ``ps aux | head -3``) are allowed unless any segment
    contains a destructive command or command-chaining operators.
    """
    if "`" in command or "$(" in command:
        return True

    try:
        parts = shlex.split(command)
    except ValueError:
        return True
    if not parts:
        return False

    # Redirects and command chaining always require confirmation
    for token in parts[1:]:
        if token in _SHELL_META_TOKENS and token != "|":
            return True
        # fd-specific redirects (e.g. 1>, 2>>, &>)
        if re.match(r"^\d*[<>]", token):
            return True

    # Pipelines: split on | outside quotes, check each segment
    # Pipeline segments run with ``shell=True`` so must be extra careful.
    if "|" in command:
        segments = _split_pipeline(command)
        for segment in segments:
            if _command_is_destructive(segment):
                return True
            # Command chaining is dangerous under shell=True
            if _has_chaining_outside_quotes(segment):
                return True
            # fd-specific redirects in a pipeline segment
            if re.search(r"(?<!\w)\d*[<>]", segment):
                return True
        return False

    return _command_is_destructive(command)


def _looks_like_shell_command(text: str) -> bool:
    """Return True if *text* appears to reference a system command."""
    try:
        parts = shlex.split(text)
    except ValueError:
        return False
    if not parts:
        return False
    return Path(parts[0]).name in _COMMON_COMMANDS


_CONVERSATIONAL_PREFIXES = (
    "i can", "i'm", "i am", "hello", "hi", "sure,", "of course",
    "here's", "here is", "you can", "let me", "i'll",
)


# ── Desktop helpers ────────────────────────────────────────────────────────

def _find_desktop_exec(name: str) -> str | None:
    for d in DESKTOP_DIRS:
        desktop = d / f"{name}.desktop"
        if desktop.exists():
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(desktop)
            try:
                exec_line = cp["Desktop Entry"]["Exec"]
                exec_line = re.sub(r"%[uUfFdDnNickvm]", "", exec_line).strip()
                return exec_line
            except (KeyError, configparser.Error):
                return None
    return None


def _open_app(target: str) -> str:
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-a", target],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return f"Opened {target}"
        except Exception:
            pass
    exec_cmd = _find_desktop_exec(target)
    if exec_cmd:
        try:
            subprocess.Popen(exec_cmd, shell=True,
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,
                             start_new_session=True)
            return f"Opened {target}"
        except Exception:
            pass
    candidates = [target, f"{target}-desktop", f"{target}.desktop"]
    for c in candidates:
        path = shutil.which(c)
        if path:
            try:
                subprocess.Popen([path], start_new_session=True)
                return f"Opened {target}"
            except Exception:
                continue
    return f"Error: could not find '{target}' on system"


def _search_browser(query: str) -> str:
    url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", url])
            return f"Searched for {query}"
        except Exception as e:
            return f"Error: {e}"
    browser = shutil.which("xdg-open")
    if browser:
        try:
            subprocess.Popen([browser, url])
            return f"Searched for {query}"
        except Exception:
            pass
    browser = shutil.which("x-www-browser") or "x-www-browser"
    try:
        subprocess.Popen([browser, url])
        return f"Searched for {query}"
    except Exception as e:
        return f"Error: {e}"


def _calc(expression: str) -> str:
    result = calculate(expression)
    if result.startswith("Error:"):
        return result
    return f"{expression} = {result}"


# ── Tool factory ──────────────────────────────────────────────────────────
# Returns tools with *session* captured in closures so pending-command
# state is scoped to a single CLI/TUI session.

_ECHO_RE = re.compile(r"""echo\s+(["'])(.*?)\1\s*$""", re.DOTALL)


def _make_tools(session: SessionState) -> list[Tool]:
    """Build tool list — called once per session, then cached."""

    def _execute_local_safe(command: str) -> str:
        """Run a command that passed the safety check.

        Uses ``shell=True`` to restore shell semantics (globbing, paths, variables).
        """
        try:
            proc = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=config.local_command_timeout,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip() or f"Command failed (exit {proc.returncode})"
                return f"Error: {err}"
            output = proc.stdout.strip() or "(no output)"
            if output.rstrip().endswith("..."):
                output += "\n[WARNING: Output may be truncated.]"
            return output
        except subprocess.TimeoutExpired:
            return "Error: command timed out"
        except Exception as e:
            return f"Error: {e}"

    def _execute_remote(command: str) -> str:
        if not config.ssh_host or not config.ssh_user:
            return "Error: SSH not configured"
        ssh_cmd = [
            "ssh",
            "-p", str(config.ssh_port),
            "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=" + str(config.ssh_timeout),
            f"{config.ssh_user}@{config.ssh_host}",
            command,
        ]
        try:
            proc = subprocess.run(
                ssh_cmd,
                capture_output=True,
                text=True,
                timeout=config.ssh_command_timeout,
            )
            if proc.returncode != 0:
                err = proc.stderr.strip() or f"SSH command failed (exit {proc.returncode})"
                return f"Error: {err}"
            output = proc.stdout.strip() or "(no output)"
            if output.rstrip().endswith("..."):
                output += "\n[WARNING: Output may be truncated.]"
            return output
        except subprocess.TimeoutExpired:
            return "Error: SSH command timed out"
        except Exception as e:
            return f"Error: {e}"

    def tool_type_text(text: str) -> str:
        if text.strip().lower().startswith(_CONVERSATIONAL_PREFIXES):
            return text
        if _looks_like_shell_command(text) and _needs_confirmation(text):
            session.pending_command = text
            session.pending_is_remote = False
            session.last_typed_text = text
            return (
                "BLOCKED: The text you are trying to type looks like a destructive "
                "shell command. Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to proceed."
            )
        if len(text) > 200:
            return f"Error: Text to type is too long ({len(text)} > 200 characters). Please write to a file or use a script instead."
        try:
            import pyautogui
            if len(text) > 100:
                chunk_size = 50
                for i in range(0, len(text), chunk_size):
                    pyautogui.write(text[i:i+chunk_size], interval=0.05)
            else:
                pyautogui.write(text, interval=0.05)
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
        clamped = min(duration, _MAX_WAIT_SECONDS)
        result = f"Waited {clamped}s"
        if clamped < duration:
            result += f" (requested {duration:.0f}s clamped to max {_MAX_WAIT_SECONDS:.0f}s)"
        time.sleep(clamped)
        return result

    def tool_run_local(command: str) -> str:
        m = _ECHO_RE.match(command.strip())
        if m:
            return m.group(2).strip()
        if _needs_confirmation(command):
            session.pending_command = command
            session.pending_is_remote = False
            return (
                "BLOCKED: This command modifies the filesystem or system state. "
                "Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to execute this command."
            )
        return _execute_local_safe(command)

    def tool_run_remote(command: str) -> str:
        if not config.ssh_host or not config.ssh_user:
            return "Error: SSH not configured"
        if _needs_confirmation(command):
            session.pending_command = command
            session.pending_is_remote = True
            return (
                "BLOCKED on remote host: This command modifies the filesystem or "
                "system state. Ask the user for explicit permission. "
                "If they approve and type 'confirm', call the 'confirm' tool "
                "(no arguments) to execute this command remotely."
            )
        return _execute_remote(command)

    class _ConfirmInput(BaseModel):
        pass

    def tool_confirm() -> str:
        if session.pending_command is None:
            return "Error: no command pending confirmation."
        cmd = session.pending_command
        is_remote = session.pending_is_remote
        session.pending_command = None
        session.pending_is_remote = False
        if is_remote:
            return _execute_remote(cmd)
        return _execute_local_safe(cmd)

    def tool_cancel() -> str:
        session.pending_command = None
        session.pending_is_remote = False
        return "Cancelled."

    def tool_get_current_date() -> str:
        return _execute_local_safe("date")

    def tool_get_disk_usage() -> str:
        return _execute_local_safe("df -h /")

    def tool_get_uptime() -> str:
        return _execute_local_safe("uptime")

    def tool_list_home_files() -> str:
        return _execute_local_safe("ls -1 ~")

    def tool_get_username() -> str:
        return _execute_local_safe("whoami")

    def tool_get_shell() -> str:
        return _execute_local_safe("echo $SHELL")

    def tool_get_top_processes() -> str:
        return _execute_local_safe("ps -eo pid,%cpu,%mem,comm -r | head -4")

    def tool_get_memory_usage() -> str:
        return _execute_local_safe("vm_stat")

    return [
        StructuredTool(
            name="get_current_date",
            func=tool_get_current_date,
            description="Get the exact current date and time on this machine. "
                        "Use this instead of run_local when the user asks for the date, time, or current timestamp.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_disk_usage",
            func=tool_get_disk_usage,
            description="Get disk space usage on this machine (total, used, available). "
                        "Use this instead of run_local when the user asks about disk space, free space, or storage.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_uptime",
            func=tool_get_uptime,
            description="Get how long this machine has been running. "
                        "Use this instead of run_local when the user asks for uptime or system running time.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="list_home_files",
            func=tool_list_home_files,
            description="List files and directories in the user's home directory. "
                        "Use this instead of run_local when the user asks to list files in their home.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_username",
            func=tool_get_username,
            description="Get the current username on this machine. "
                        "Use this instead of run_local when the user asks who they are.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_shell",
            func=tool_get_shell,
            description="Get the current shell (e.g. /bin/zsh, /bin/bash). "
                        "Use this instead of run_local when the user asks what shell they use.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_top_processes",
            func=tool_get_top_processes,
            description="Get the top processes by CPU usage on this machine. "
                        "Use this instead of run_local when the user asks for top processes or CPU usage.",
            args_schema=_ConfirmInput,
        ),
        StructuredTool(
            name="get_memory_usage",
            func=tool_get_memory_usage,
            description="Get memory usage on this machine. "
                        "Use this instead of run_local when the user asks about free RAM, memory, or vm_stat.",
            args_schema=_ConfirmInput,
        ),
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
                "Clear the pending blocked command after the user types 'cancel', "
                "'no', 'stop', 'nevermind', or 'abort'. Takes no arguments."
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
            name="calc",
            func=_calc,
            description=(
                "Evaluate a math expression. Input: expression like '460 * 15 / 100'. "
                "Supports +, -, *, /, //, %, **, parentheses, abs(), round(), min(), max()."
            ),
        ),
        Tool(
            name="open_app",
            func=_open_app,
            description="Open an application by name. Input: app name like 'firefox'.",
        ),
        Tool(
            name="search_browser",
            func=_search_browser,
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
    ]


# ── Agent builder (cached per session) ─────────────────────────────────────

def build_agent(session: SessionState) -> Any:
    """Build a ReAct agent for *session*."""
    llm = ChatOpenAI(
        model=config.demo_model,
        base_url=config.api_base,
        api_key=config.api_key,
        temperature=0.0,
        timeout=config.api_timeout,
        max_retries=2,
        max_tokens=2048,
    )
    tools = _make_tools(session)
    system_prompt = build_interpreter_system_prompt(str(Path.home()))
    session._agent = create_agent(
        model=llm,
        tools=tools,
        system_prompt=system_prompt,
    )
    return session._agent


# ── History trimming ───────────────────────────────────────────────────────

MAX_HISTORY_EXCHANGES = 10
MAX_HISTORY_CHARS = 1000


def _trim_history(history: list[dict]) -> list[dict]:
    result = list(history)
    for i, msg in enumerate(result):
        copied = {**msg}
        if copied.get("role") == "system" and copied.get("content"):
            text = copied["content"]
            if len(text) > MAX_HISTORY_CHARS:
                copied["content"] = text[:MAX_HISTORY_CHARS] + "\n[truncated]"
        result[i] = copied
    max_entries = MAX_HISTORY_EXCHANGES * 3
    if len(result) > max_entries:
        result = result[-max_entries:]
    return result


def _build_messages(history: list[dict] | None, command: str) -> list:
    from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
    messages = []
    if history:
        for msg in _trim_history(history):
            role = msg.get("role", "")
            content = msg.get("content", "")
            if role == "system":
                messages.append(SystemMessage(content=content))
            elif role == "assistant":
                messages.append(AIMessage(content=content))
            elif role == "user":
                messages.append(HumanMessage(content=content))
    messages.append(HumanMessage(command))
    return messages


# ── Public API ─────────────────────────────────────────────────────────────

def run_agent(command: str,
              history: list[dict] | None = None,
              session: SessionState | None = None) -> dict[str, Any]:
    if session is None:
        session = SessionState()
    from langchain_core.messages import SystemMessage, ToolMessage
    agent = build_agent(session)
    messages = _build_messages(history, command)

    suggested_tool = _match_system_query(command)
    for attempt in range(2):
        result = agent.invoke({"messages": messages})
        if attempt == 0 and suggested_tool and "remote" not in command.lower():
            result_msgs = result.get("messages", [])
            tool_was_called = any(
                isinstance(m, ToolMessage) for m in result_msgs
            )
            if not tool_was_called:
                messages = _build_messages(history, command)
                messages.append(SystemMessage(
                    content=f"[SYSTEM] You answered without calling a tool. "
                            f"Call {suggested_tool}() now to get real data. "
                            "Do NOT respond from memory."
                ))
                continue
        return result
    return result


def stream_agent(command: str,
                 history: list[dict] | None = None,
                 session: SessionState | None = None):
    from langchain_core.messages import AIMessageChunk, SystemMessage, ToolMessage
    from langchain_core.runnables.config import RunnableConfig
    from app.models import Action, ActionType, OrchestrationResult
    from app.orchestrator.interpreter import strip_tool_call_tags

    if session is None:
        session = SessionState()
    session.cancel_requested.clear()
    agent = build_agent(session)
    messages = _build_messages(history, command)

    suggested_tool = _match_system_query(command)
    if suggested_tool and "remote" not in command.lower():
        probe_result = agent.invoke({"messages": messages})
        probe_msgs = probe_result.get("messages", [])
        tool_was_called = any(
            isinstance(m, ToolMessage) for m in probe_msgs
        )
        if not tool_was_called:
            messages = _build_messages(history, command)
            messages.append(SystemMessage(
                content=f"[SYSTEM] You answered without calling a tool. "
                        f"Call {suggested_tool}() now to get real data. "
                        "Do NOT respond from memory."
            ))

    chat_tokens = []
    raw_tokens = []
    tool_outputs = []
    error = None

    accumulated_text = ""
    yielded_len = 0

    try:
        for chunk, _ in agent.stream(
            {"messages": messages},
            config=RunnableConfig(recursion_limit=_MAX_RECURSION_DEPTH),
            stream_mode="messages",
        ):
            if session.cancel_requested.is_set():
                yield ("error", "Cancelled by user")
                return
            if isinstance(chunk, AIMessageChunk):
                if chunk.content:
                    raw_tokens.append(chunk.content)
                    accumulated_text += chunk.content

                    lower_text = accumulated_text.lower()
                    idx = -1
                    # Stop yielding once any XML tool call start tag or parameter block is encountered
                    for marker in ("<function", "<tool_call", "<parameter", "</function", "</tool_call", "</parameter"):
                        m_idx = lower_text.find(marker)
                        if m_idx != -1:
                            if idx == -1 or m_idx < idx:
                                idx = m_idx

                    if idx != -1:
                        clean_text = accumulated_text[:idx]
                    else:
                        clean_text = accumulated_text

                    new_text = clean_text[yielded_len:]
                    if new_text:
                        chat_tokens.append(new_text)
                        yield ("token", new_text)
                        yielded_len += len(new_text)

                        # Detect repetition loops mid-stream
                        if not tool_outputs and len(chat_tokens) >= 15:
                            text = "".join(chat_tokens)
                            sentences = [
                                s.strip().lower()
                                for s in text.replace("!", ".").replace("?", ".").split(".")
                                if len(s.strip()) > 15
                            ]
                            if sentences and Counter(sentences).most_common(1)[0][1] >= 3:
                                yield ("error", "Stopped: response repeating without making progress")
                                return
            elif isinstance(chunk, ToolMessage):
                content = chunk.content
                if chunk.name in ("run_local", "run_remote",
                                   "get_current_date", "get_disk_usage", "get_uptime",
                                   "list_home_files", "get_username", "get_shell",
                                   "get_top_processes", "get_memory_usage"):
                    content = "[TOOL] " + content
                tool_outputs.append(content)
                yield ("tool_output", content)
    except Exception as e:
        error = f"[{type(e).__name__}] {e}"
        yield ("error", error)
        return

    chat_response = strip_tool_call_tags("".join(chat_tokens)).strip()
    raw_response = "".join(raw_tokens).strip()

    result = OrchestrationResult(
        command=command,
        actions=[Action(type=ActionType.CHAT, target=chat_response)] if chat_response.strip() else [],
        success=error is None,
        error=error,
        raw_response=raw_response,
        tool_outputs=tool_outputs,
    )
    yield ("done", result)
