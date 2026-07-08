import threading
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class SessionState:
    pending_command: Optional[str] = None
    pending_target: str = "local"
    last_typed_text: Optional[str] = None
    vm_ip: Optional[str] = None
    _agent: Any = None
    cancel_requested: threading.Event = field(default_factory=threading.Event)
    processing: threading.Event = field(default_factory=threading.Event)
