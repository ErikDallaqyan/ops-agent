import re
import sys
import subprocess
import shutil
import configparser
import urllib.parse
from pathlib import Path

from app.config import config
from app.calculator import calculate
from app.session import SessionState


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


def get_vm_ip(session: SessionState, force_refresh: bool = False) -> str:
    if not force_refresh and session.vm_ip:
        return session.vm_ip
    if not config.ssh_host or not config.ssh_user:
        return "Error: SSH not configured"
    result = execute_remote(
        f"virsh --connect qemu:///session domifaddr {config.vm_name}"
    )
    if result.startswith("Error:"):
        return result
    for line in result.split("\n"):
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "ipv4":
            ip = parts[3].split("/")[0]
            session.vm_ip = ip
            return ip
    return (
        "Error: could not determine VM IP (virsh domifaddr returned no ipv4 address"
        " — is itsm-vm running?)"
    )


def execute_vm(command: str, session: SessionState) -> str:
    if not config.ssh_host or not config.ssh_user or not config.vm_ssh_user:
        return "Error: VM SSH not configured"
    vm_ip = get_vm_ip(session)
    if vm_ip.startswith("Error:"):
        return vm_ip

    def _run(ip: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [
                "ssh",
                "-J", f"{config.ssh_user}@{config.ssh_host}:{config.ssh_port}",
                "-p", str(config.vm_ssh_port),
                "-o", "BatchMode=yes",
                "-o", f"ConnectTimeout={config.ssh_timeout}",
                f"{config.vm_ssh_user}@{ip}",
                command,
            ],
            capture_output=True,
            text=True,
            timeout=config.vm_command_timeout,
        )

    def _format_output(proc: subprocess.CompletedProcess) -> str:
        output = proc.stdout.strip() or "(no output)"
        if output.rstrip().endswith("..."):
            output += "\n[WARNING: Output may be truncated.]"
        lines = output.split("\n")
        if len(lines) > _MAX_OUTPUT_LINES:
            output = "\n".join(lines[: _OUTPUT_KEEP_LINES])
            output += f"\n[WARNING: Output truncated from {len(lines)} to {_OUTPUT_KEEP_LINES} lines.]"
        return output

    try:
        proc = _run(vm_ip)
        if proc.returncode == 0:
            return _format_output(proc)
        err = proc.stderr.strip()
        if proc.returncode == 255 or (
            err
            and any(
                kw in err
                for kw in ("Could not resolve hostname", "Connection refused", "Connection timed out")
            )
        ):
            session.vm_ip = None
            vm_ip = get_vm_ip(session, force_refresh=True)
            if vm_ip.startswith("Error:"):
                return vm_ip
            proc = _run(vm_ip)
            if proc.returncode == 0:
                return _format_output(proc)
            err = proc.stderr.strip() or f"SSH command failed (exit {proc.returncode})"
            return f"Error: {err}"
        err = err or f"SSH command failed (exit {proc.returncode})"
        return f"Error: {err}"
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
