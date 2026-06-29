import subprocess
import time

from app.config import config
from app.models import RunResult


def run_rblox() -> RunResult:
    cmd = [config.rblox_command] + config.rblox_args
    start = time.time()

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=config.rblox_timeout,
        )
        duration = time.time() - start
        return RunResult(
            command=config.rblox_command,
            args=config.rblox_args,
            return_code=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            duration_seconds=duration,
        )
    except subprocess.TimeoutExpired as e:
        duration = time.time() - start
        return RunResult(
            command=config.rblox_command,
            args=config.rblox_args,
            return_code=-1,
            stdout=e.output or "",
            stderr=e.stderr or "",
            duration_seconds=duration,
        )
    except FileNotFoundError:
        return RunResult(
            command=config.rblox_command,
            args=config.rblox_args,
            return_code=-1,
            stdout="",
            stderr=f"Command '{config.rblox_command}' not found. Is it installed?",
            duration_seconds=0.0,
        )
