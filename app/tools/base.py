import re
import sys
import subprocess
import shutil
import configparser
import urllib.parse
from pathlib import Path

from app.config import config
from app.calculator import calculate


DESKTOP_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
]

_ECHO_RE = re.compile(r"""echo\s+(["'])(.*?)\1\s*$""", re.DOTALL)
_MAX_OUTPUT_LINES = 80
_OUTPUT_KEEP_LINES = 40


def execute_local_safe(command: str) -> str:
    try:
        proc = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            text=True,
            timeout=config.local_command_timeout,
        )
        stderr = proc.stderr.strip()
        if proc.returncode != 0:
            err = stderr or f"Command failed (exit {proc.returncode})"
            return f"Error: {err}"
        output = proc.stdout.strip()
        if not output:
            if stderr:
                return f"Error: {stderr}"
            return "(no output)"
        if output.rstrip().endswith("..."):
            output += "\n[WARNING: Output may be truncated.]"
        lines = output.split("\n")
        if len(lines) > _MAX_OUTPUT_LINES:
            output = "\n".join(lines[: _OUTPUT_KEEP_LINES])
            output += f"\n[WARNING: Output truncated from {len(lines)} to {_OUTPUT_KEEP_LINES} lines.]"
        return output
    except subprocess.TimeoutExpired:
        return "Error: command timed out"
    except Exception as e:
        return f"Error: {e}"


def execute_remote(command: str) -> str:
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
        lines = output.split("\n")
        if len(lines) > _MAX_OUTPUT_LINES:
            output = "\n".join(lines[: _OUTPUT_KEEP_LINES])
            output += f"\n[WARNING: Output truncated from {len(lines)} to {_OUTPUT_KEEP_LINES} lines.]"
        return output
    except subprocess.TimeoutExpired:
        return "Error: SSH command timed out"
    except Exception as e:
        return f"Error: {e}"


def find_desktop_exec(name: str) -> str | None:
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


def open_app(target: str) -> str:
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-a", target],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return f"Opened {target}"
        except Exception:
            pass
    exec_cmd = find_desktop_exec(target)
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


def search_browser(query: str) -> str:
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


def calc(expression: str) -> str:
    result = calculate(expression)
    if result.startswith("Error:"):
        return result
    return f"{expression} = {result}"
