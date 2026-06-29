from dataclasses import dataclass, field


@dataclass
class Config:
    api_base: str = "http://localhost:11434/v1"
    demo_model: str = "llama3.1:8b"
    core_model: str = "llama3.1:8b"

    rblox_command: str = "rblox"
    rblox_args: list[str] = field(default_factory=lambda: ["--all"])

    api_timeout: int = 120
    rblox_timeout: int = 300
    action_delay: float = 0.5
    local_command_timeout: int = 30

    log_dir: str = "app/logs"

    ssh_host: str = "192.168.1.17"
    ssh_user: str = "ero"
    ssh_port: int = 22
    ssh_timeout: int = 10
    ssh_command_timeout: int = 30


config = Config()
