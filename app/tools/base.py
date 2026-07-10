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


_SHUTDOWN_COMMANDS = frozenset({
    "shutdown", "reboot", "halt", "poweroff",
})

_SYSTEMCTL_SHUTDOWN_SUBCOMMANDS = frozenset({
    "poweroff", "reboot", "halt", "shutdown",
    "stop", "start", "restart", "reload",
    "enable", "disable", "mask", "unmask",
    "daemon-reload", "kill",
})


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


def _is_shutdown_command(command: str) -> bool:
    try:
        parts = command.split()
    except Exception:
        return False
    if not parts:
        return False
    if parts[0] == "sudo":
        parts = parts[1:]
    if not parts:
        return False
    base = Path(parts[0]).name
    if base in _SHUTDOWN_COMMANDS:
        return True
    if base == "systemctl" and len(parts) > 1:
        return parts[1] in _SYSTEMCTL_SHUTDOWN_SUBCOMMANDS
    return False


_SHUTDOWN_SUDOERS_LINE = (
    "{user} ALL=(ALL) NOPASSWD: /usr/sbin/poweroff, /usr/sbin/reboot, "
    "/usr/sbin/shutdown, /usr/sbin/halt, /usr/bin/systemctl"
)


def execute_remote(command: str, timeout_override: int | None = None) -> str:
    if not config.ssh_host or not config.ssh_user:
        return "Error: SSH not configured"

    is_shutdown = _is_shutdown_command(command)
    if is_shutdown:
        command = f"{command} --no-wall >/dev/null 2>&1; echo 'Shutdown command sent'"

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
            timeout=timeout_override or config.ssh_command_timeout,
        )
        if proc.returncode != 0:
            err = proc.stderr.strip() or f"SSH command failed (exit {proc.returncode})"
            if is_shutdown:
                if "password is required" in err or "password required" in err:
                    line = _SHUTDOWN_SUDOERS_LINE.format(user=config.ssh_user)
                    return (
                        "Error: passwordless sudo not configured for shutdown commands. "
                        "Run this on the Linux host to fix:\n"
                        f"echo '{line}' | sudo tee /etc/sudoers.d/ops-shutdown"
                    )
                return "Shutdown command sent"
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
        if is_shutdown:
            return "Shutdown command sent"
        return "Error: SSH command timed out"
    except Exception as e:
        return f"Error: {e}"


def get_vm_ip(session: SessionState, force_refresh: bool = False) -> str:
    if not force_refresh and session.vm_ip:
        return session.vm_ip
    if not config.ssh_host or not config.ssh_user:
        return "Error: SSH not configured"
    result = execute_remote(
        f"sudo virsh --connect qemu:///system domifaddr {config.vm_name}",
        timeout_override=config.vm_ip_discovery_timeout,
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
        " — is ops-vm running?)"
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

    def _is_connection_error(proc: subprocess.CompletedProcess) -> bool:
        err = proc.stderr.strip()
        return proc.returncode == 255 or any(
            kw in err
            for kw in ("Could not resolve hostname", "Connection refused", "Connection timed out")
        )

    for attempt in range(2):
        try:
            proc = _run(vm_ip)
        except subprocess.TimeoutExpired:
            if attempt == 0:
                session.vm_ip = None
                vm_ip = get_vm_ip(session, force_refresh=True)
                if vm_ip.startswith("Error:"):
                    return vm_ip
                continue
            return "Error: SSH command timed out"
        except Exception as e:
            return f"Error: {e}"

        if proc.returncode == 0:
            return _format_output(proc)

        if attempt == 0 and _is_connection_error(proc):
            session.vm_ip = None
            vm_ip = get_vm_ip(session, force_refresh=True)
            if vm_ip.startswith("Error:"):
                return vm_ip
            continue

        err = proc.stderr.strip() or f"SSH command failed (exit {proc.returncode})"
        return f"Error: {err}"

    return "Error: SSH command failed after retry"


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


_MACOS_APP_DIRS = [
    Path("/Applications"),
    Path("/System/Applications"),
]


def _find_app_on_macos(name: str) -> str | None:
    name_lower = name.lower().strip()
    if not name_lower:
        return None

    for app_dir in _MACOS_APP_DIRS:
        if not app_dir.is_dir():
            continue
        try:
            for p in app_dir.iterdir():
                if p.suffix != ".app":
                    continue
                if p.stem.lower() == name_lower:
                    return p.stem
        except PermissionError:
            continue

    best = None
    for app_dir in _MACOS_APP_DIRS:
        if not app_dir.is_dir():
            continue
        try:
            for p in app_dir.iterdir():
                if p.suffix != ".app":
                    continue
                stem = p.stem
                sl = stem.lower()
                if name_lower in sl or sl in name_lower:
                    if best is None or len(stem) < len(best):
                        best = stem
        except PermissionError:
            continue

    return best


def open_app(target: str) -> str:
    def _try_open(name: str) -> str | None:
        try:
            r = subprocess.run(
                ["open", "-a", name],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            if r.returncode == 0:
                return f"Opened {name}"
        except Exception:
            pass
        return None

    if sys.platform == "darwin":
        result = _try_open(target)
        if result:
            return result

        found = _find_app_on_macos(target)
        if found and found.lower() != target.lower():
            result = _try_open(found)
            if result:
                return result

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
            r = subprocess.run(["open", url], timeout=5)
            if r.returncode == 0:
                return f"Searched for {query}"
        except Exception:
            pass
        return "Error: could not open browser"
    browser = shutil.which("xdg-open")
    if browser:
        try:
            r = subprocess.run([browser, url], timeout=5)
            if r.returncode == 0:
                return f"Searched for {query}"
        except Exception:
            pass
    browser = shutil.which("x-www-browser") or "x-www-browser"
    try:
        r = subprocess.run([browser, url], timeout=5)
        if r.returncode == 0:
            return f"Searched for {query}"
    except Exception:
        pass
    return "Error: could not open browser"


def calc(expression: str) -> str:
    result = calculate(expression)
    if result.startswith("Error:"):
        return result
    return f"{expression} = {result}"
