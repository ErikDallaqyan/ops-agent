from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class ActionType(str, Enum):
    OPEN_APP = "open_app"
    CLICK = "click"
    TYPE = "type"
    PRESS = "press"
    SEARCH_BROWSER = "search_browser"
    WAIT = "wait"
    CHAT = "chat"
    CALC = "calc"
    RUN_REMOTE = "run_remote"
    RUN_LOCAL = "run_local"


@dataclass
class Action:
    type: ActionType
    target: str = ""


@dataclass
class OrchestrationResult:
    command: str
    actions: list[Action]
    success: bool
    error: Optional[str] = None
    raw_response: Optional[str] = None
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class RunResult:
    command: str
    args: list[str]
    return_code: int
    stdout: str
    stderr: str
    duration_seconds: float
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class Analysis:
    summary: str
    failed_tests: list[str]
    failure_reasons: list[str]
    investigation_steps: list[str]
    raw_analysis: str
    passed: bool
    timestamp: datetime = field(default_factory=datetime.now)


@dataclass
class Srerun:
    run: RunResult
    analysis: Optional[Analysis] = None
    timestamp: datetime = field(default_factory=datetime.now)
