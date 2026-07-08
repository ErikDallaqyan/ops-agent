import os
import re
from dataclasses import dataclass, field


def _load_env() -> None:
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            line = re.sub(r"\s+#.*$", "", line).strip()
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            while len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            if key and key not in os.environ:
                os.environ[key] = val


_load_env()


def _safe_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


@dataclass
class Config:
    api_base: str = os.environ.get("ITSM_API_BASE", "http://localhost:8082/v1")
    api_key: str = os.environ.get("ITSM_API_KEY", "ollama")
    api_timeout: int = 120

    demo_model: str = os.environ.get("ITSM_DEMO_MODEL", "qwen3-coder-30b-a3b")
    core_model: str = os.environ.get("ITSM_CORE_MODEL", "qwen3-coder-30b-a3b")
    max_tokens: int = _safe_int(os.environ.get("ITSM_MAX_TOKENS", "8192"), 8192)

    rblox_command: str = "rblox"
    rblox_args: list[str] = field(default_factory=lambda: ["--all"])
    rblox_timeout: int = 300
    max_output_chars: int = 50000

    ssh_host: str = os.environ.get("ITSM_SSH_HOST", "")
    ssh_user: str = os.environ.get("ITSM_SSH_USER", "")
    ssh_port: int = _safe_int(os.environ.get("ITSM_SSH_PORT", "22"), 22)
    ssh_timeout: int = 15
    ssh_command_timeout: int = 30

    local_command_timeout: int = 30

    max_wait_seconds: float = 60.0
    agent_recursion_limit: int = 25
    stream_timeout_seconds: int = 120
    agent_context_max_exchanges: int = 10
    agent_context_max_chars: int = 1000

    conversation_max_entries: int = 30
    conversation_max_chars: int = 50000

    calc_max_recursion_depth: int = 50
    max_pow_exponent: int = 10000

    type_max_length: int = 200
    type_chunk_size: int = 50
    type_interval: float = 0.05

    max_log_lines: int = 200
    version: str = "v0.1.0"

    log_dir: str = os.environ.get("ITSM_LOG_DIR", "app/logs")

    vm_name: str = os.environ.get("ITSM_VM_NAME", "itsm-vm")
    vm_ssh_user: str = os.environ.get("ITSM_VM_SSH_USER", "")
    vm_ssh_port: int = _safe_int(os.environ.get("ITSM_VM_SSH_PORT", "22"), 22)
    vm_command_timeout: int = 45
    vm_ip_discovery_timeout: int = 15

    def check_ssh_config(self) -> None:
        if (self.ssh_host and not self.ssh_user) or (self.ssh_user and not self.ssh_host):
            raise ValueError("Invalid SSH configuration: both ITSM_SSH_HOST and ITSM_SSH_USER must be set")

    def check_vm_config(self) -> None:
        if not self.vm_ssh_user:
            raise ValueError("ITSM_VM_SSH_USER must be set to use VM tools")


config = Config()
