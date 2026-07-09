# itsm-agent

LLM-powered ITSM assistant for macOS. Uses a LangChain agent loop with tools for PC orchestration, VM management, and SRE test analysis. Fully local.

## Stack

- **Python 3.11+**
- **LangChain** — agent loop (tool binding, streaming)
- **OpenAI-compatible API** (Ollama / llama.cpp / vLLM)
- **Textual** — TUI interface
- **pyautogui** — keyboard/mouse control

> **Platform:** macOS (primary) / Linux. Windows is not supported.

## Models

| Role | Model |
|------|-------|
| All | `qwen3-coder-30b-a3b` |
| All | `qwen2.5-coder:14b` |

Configure in `app/config.py`.

## Usage

```bash
python3 -m app
```

### Demo — PC Orchestration
```
> check disk space
> top 3 processes by cpu
> run uname -a on the remote PC
> start the vm on the linux host
> memory in the vm
> stop the vm on the linux host
```

### Core — SRE Analysis
```
> core:
```

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -e .
```

Copy `.env.example` to `.env` and configure:

```
ITSM_API_BASE=http://localhost:8082/v1
ITSM_API_KEY=ollama
ITSM_MODEL=qwen2.5-coder:14b
ITSM_SSH_HOST=    # Linux jump host IP/hostname
ITSM_SSH_USER=    # SSH user on the jump host
ITSM_VM_NAME=itsm-vm       # QEMU/KVM VM name managed via virsh
ITSM_VM_SSH_USER=          # SSH user inside the VM guest
ITSM_VM_SSH_PORT=22
```

`ITSM_SSH_HOST` + `ITSM_SSH_USER` are required for remote/VM tools. `ITSM_VM_SSH_USER` is required for VM tools.

## Tools (LangChain Agent)

The agent decides which tool to call based on the user's request:

| Tool | Description |
|------|-------------|
| `run_local` | Execute shell commands on this machine |
| `run_remote` | Execute shell commands on the remote Linux jump host via SSH |
| `run_vm` | Execute shell commands inside the VM via SSH ProxyJump through the Linux host |
| `file_transfer` | Transfer a file from this Mac to the VM via rsync + SSH ProxyJump |
| `calc` | Safe math evaluation (`+`, `-`, `*`, `/`, `%`, `**`, `abs()`, etc.) |
| `open_app` | Open an application by name |
| `search_browser` | Open browser and search |
| `type` | Type text at cursor |
| `press` | Press a keyboard key |
| `wait` | Pause for N seconds |
| `confirm` | Execute the last blocked destructive command after user approval |
| `cancel` | Clear the pending blocked command |

### Execution chain

```
Mac (run_local) ──SSH──→ Linux host (run_remote) ──SSH ProxyJump──→ VM (run_vm)
```

- **`run_remote`** — single SSH hop from Mac to the Linux host (key-based auth, `BatchMode=yes`).
- **`run_vm`** — two-hop SSH via `-J` (ProxyJump) through the Linux host into the VM. VM IP is auto-discovered from `virsh domifaddr` and cached per session. On connection failure, the IP cache is invalidated and rediscovery is attempted once.

### VM management flow

The LLM automatically handles the lifecycle:
- **Start/stop/status** → `run_remote` with `sudo virsh --connect qemu:///system`
- **Commands inside the VM** → `run_vm` (disk, memory, processes, etc.)
- **VM not running?** The LLM detects the error from `get_vm_ip` and falls back to starting the VM first.

> **Prerequisite:** The Linux host's SSH user needs passwordless sudo for `virsh`. Add to `/etc/sudoers.d/itsm-virsh`:
> ```
> ero ALL=(ALL) NOPASSWD: /usr/bin/virsh
> ```

## Project Structure

```
itsm-agent/
├── app/
│   ├── __main__.py              # entry point, launches TUI
│   ├── tui.py                   # Textual TUI interface
│   ├── config.py                # API host, models, timeouts, VM config
│   ├── prompts.py               # LLM prompt templates
│   ├── models.py                # Dataclasses
│   ├── llm.py                   # LangChain ChatOpenAI client
│   ├── agent.py                 # Agent builder + stream loop (handles tool_calls, XML tags, JSON tool calls)
│   ├── calculator.py            # Safe AST-based math evaluator
│   ├── security.py              # Destructive command detection + confirmation flow
│   ├── session.py               # Per-session state (pending commands, VM IP cache)
│   ├── history.py               # Message history builder
│   ├── tools/
│   │   ├── base.py              # execute_local_safe, execute_remote, get_vm_ip, execute_vm
│   │   └── registry.py          # make_tools() — wires all tools with security gating
│   ├── orchestrator/
│   │   └── interpreter.py       # Agent invocation → OrchestrationResult
│   ├── sre/
│   │   ├── runner.py            # Run rblox
│   │   ├── analyzer.py          # Analyze output via LLM
│   │   └── logger.py            # Log to disk
│   └── logs/                    # Timestamped JSON logs
├── tests/
│   ├── test_agent.py            # VM tool tests, JSON parser tests
│   ├── test_config.py
│   ├── test_calculator.py
│   └── test_interpreter.py
├── demo/
│   └── README.md                # Demo requirements & walkthrough
├── pyproject.toml               # Dependencies & metadata
├── .env.example                 # Environment variable template
└── README.md
```

## Architecture

1. User sends a command → TUI (`tui.py`)
2. Agent (`agent.py`) built per session with tools from `tools/registry.py`
3. LLM streams decisions via `stream_agent()` which handles three calling conventions:
   - OpenAI `tool_calls` attribute (native function calling)
   - `<function>` XML tags in content
   - `{"name": "...", "arguments": {...}}` JSON blocks in content
4. Tool functions in `tools/base.py` execute commands and return output
5. Results flow back as `StreamEvent` tuples (`"token"`, `"tool_output"`, `"error"`, `"done"`)
6. TUI displays tool outputs in real-time and final chat on completion
7. Destructive commands go through a confirmation gate (`security.py`) — LLM must call `confirm()` after user approval
