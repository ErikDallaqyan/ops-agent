import json
from datetime import datetime
from pathlib import Path

from app.config import config
from app.models import Srerun


def _log_path() -> Path:
    path = Path(config.log_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_run(srerun: Srerun) -> Path:
    log_dir = _log_path()
    timestamp = srerun.timestamp.strftime("%Y%m%d_%H%M%S_%f")
    filepath = log_dir / f"srerun_{timestamp}.json"

    data = {
        "timestamp": srerun.timestamp.isoformat(),
        "run": {
            "command": srerun.run.command,
            "args": srerun.run.args,
            "return_code": srerun.run.return_code,
            "duration_seconds": srerun.run.duration_seconds,
            "stdout": srerun.run.stdout,
            "stderr": srerun.run.stderr,
        },
        "analysis": None,
    }

    if srerun.analysis:
        data["analysis"] = {
            "summary": srerun.analysis.summary,
            "failed_tests": srerun.analysis.failed_tests,
            "failure_reasons": srerun.analysis.failure_reasons,
            "investigation_steps": srerun.analysis.investigation_steps,
            "raw_analysis": srerun.analysis.raw_analysis,
            "passed": srerun.analysis.passed,
            "timestamp": srerun.analysis.timestamp.isoformat(),
        }

    filepath.write_text(json.dumps(data, indent=2, ensure_ascii=False))
    return filepath
