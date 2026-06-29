import sys
import time
import subprocess
import shutil
import configparser
import re
from pathlib import Path


try:
    import pyautogui
except ImportError:
    pyautogui = None

from app.config import config
from app.models import Action, ActionType, OrchestrationResult
from app.calculator import calculate

DESKTOP_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
]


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


def _open_app(target: str) -> str | None:
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", "-a", target],
                             stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            return None
        except Exception:
            pass

    exec_cmd = _find_desktop_exec(target)

    if exec_cmd:
        try:
            subprocess.Popen(
                exec_cmd,
                shell=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            return None
        except Exception:
            pass

    candidates = [target, f"{target}-desktop", f"{target}.desktop"]
    for c in candidates:
        path = shutil.which(c)
        if path:
            try:
                subprocess.Popen([path], start_new_session=True)
                return None
            except Exception:
                continue

    return f"Could not find '{target}' on system"


def _search_browser(query: str) -> str | None:
    url = f"https://www.google.com/search?q={query}"
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", url])
            return None
        except Exception as e:
            return f"Failed to open browser: {e}"
    browser = shutil.which("xdg-open")
    if browser:
        try:
            subprocess.Popen([browser, url])
            return None
        except Exception:
            pass
    try:
        subprocess.Popen(["x-www-browser", url])
        return None
    except Exception as e:
        return f"Failed to open browser: {e}"


def _type_text(text: str) -> str | None:
    if not pyautogui:
        return "pyautogui not installed"
    pyautogui.write(text, interval=0.05)
    return None


def _press_key(key: str) -> str | None:
    if not pyautogui:
        return "pyautogui not installed"
    pyautogui.press(key)
    return None


def _wait(seconds: float) -> str | None:
    try:
        time.sleep(float(seconds))
    except ValueError:
        time.sleep(1)
    return None


def _run_local(command: str) -> tuple[str | None, str | None]:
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
            return None, err
        return proc.stdout.strip() or None, None
    except subprocess.TimeoutExpired:
        return None, "Command timed out"
    except Exception as e:
        return None, str(e)


# Requires key-based SSH auth (password prompts will hang).
def _run_remote(command: str) -> tuple[str | None, str | None]:
    if not config.ssh_host:
        return None, "SSH not configured"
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
            return None, err
        return proc.stdout.strip() or None, None
    except subprocess.TimeoutExpired:
        return None, "SSH command timed out"


def execute(result: OrchestrationResult) -> tuple[list[str], list[str]]:
    successes = []
    errors = []
    if not result.success:
        return [], [result.error]

    for action in result.actions:
        if action.type in (ActionType.CHAT, ActionType.CLICK):
            continue

        time.sleep(config.action_delay)

        try:
            err = None
            handled = False
            if action.type == ActionType.OPEN_APP:
                err = _open_app(action.target)
            elif action.type == ActionType.SEARCH_BROWSER:
                err = _search_browser(action.target)
            elif action.type == ActionType.TYPE:
                err = _type_text(action.target)
            elif action.type == ActionType.PRESS:
                err = _press_key(action.target)
            elif action.type == ActionType.WAIT:
                err = _wait(action.target)
            elif action.type == ActionType.RUN_REMOTE:
                out, err = _run_remote(action.target)
                if err:
                    errors.append(err)
                else:
                    successes.append(f"{action.type.value}: {out}" if out else action.type.value)
                handled = True
            elif action.type == ActionType.RUN_LOCAL:
                out, err = _run_local(action.target)
                if err:
                    errors.append(err)
                else:
                    successes.append(f"{action.type.value}: {out}" if out else action.type.value)
                handled = True
            elif action.type == ActionType.CALC:
                result_str = calculate(action.target)
                successes.append(f"{action.type.value}: {result_str}")
                handled = True
            if not handled:
                if err:
                    errors.append(err)
                else:
                    successes.append(action.type.value)
        except Exception as e:
            errors.append(str(e))

    return successes, errors
