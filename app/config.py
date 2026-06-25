from dataclasses import dataclass, field


@dataclass
class Config:
    api_base: str = "http://192.168.1.15:8082/v1"
    demo_model: str = "qwen3-coder-30b-a3b"
    core_model: str = "llama3.3:70b"

    rblox_command: str = "rblox"
    rblox_args: list[str] = field(default_factory=lambda: ["--all"])

    api_timeout: int = 120
    rblox_timeout: int = 300
    action_delay: float = 0.5

    log_dir: str = "app/logs"


config = Config()
