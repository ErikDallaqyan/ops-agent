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


def _click(target: str) -> str | None:
    if not pyautogui:
        return "pyautogui not installed"
    pyautogui.click()
    return None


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


def execute(result: OrchestrationResult) -> tuple[list[str], list[str]]:
    successes = []
    errors = []
    if not result.success:
        return [], [result.error]

    for action in result.actions:
        if action.type == ActionType.CHAT:
            continue

        time.sleep(config.action_delay)

        try:
            err = None
            if action.type == ActionType.OPEN_APP:
                err = _open_app(action.target)
            elif action.type == ActionType.SEARCH_BROWSER:
                err = _search_browser(action.target)
            elif action.type == ActionType.CLICK:
                err = _click(action.target)
            elif action.type == ActionType.TYPE:
                err = _type_text(action.target)
            elif action.type == ActionType.PRESS:
                err = _press_key(action.target)
            elif action.type == ActionType.WAIT:
                err = _wait(action.target)
            if err:
                errors.append(err)
            else:
                successes.append(action.type.value)
        except Exception as e:
            errors.append(str(e))

    return successes, errors
