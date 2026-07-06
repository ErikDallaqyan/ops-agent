import os
from dataclasses import dataclass, field

def _load_env() -> None:
    env_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".env"))
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip()
                    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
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
    demo_model: str = os.environ.get("ITSM_DEMO_MODEL", "qwen3-coder-30b-a3b")
    core_model: str = os.environ.get("ITSM_CORE_MODEL", "qwen3-coder-30b-a3b")

    rblox_command: str = "rblox"
    rblox_args: list[str] = field(default_factory=lambda: ["--all"])

    api_timeout: int = 120
    rblox_timeout: int = 300
    action_delay: float = 0.5
    local_command_timeout: int = 30

    log_dir: str = os.environ.get("ITSM_LOG_DIR", "app/logs")

    ssh_host: str = os.environ.get("ITSM_SSH_HOST", "")
    ssh_user: str = os.environ.get("ITSM_SSH_USER", "")
    ssh_port: int = _safe_int(os.environ.get("ITSM_SSH_PORT", "22"), 22)
    ssh_timeout: int = 15
    ssh_command_timeout: int = 30

    def __post_init__(self) -> None:
        pass

    def check_ssh_config(self) -> None:
        if (self.ssh_host and not self.ssh_user) or (self.ssh_user and not self.ssh_host):
            raise ValueError("Invalid SSH configuration: both ITSM_SSH_HOST and ITSM_SSH_USER must be set")


config = Config()
