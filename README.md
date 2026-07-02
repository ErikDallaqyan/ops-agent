# itsm-agent

LLM-powered ITSM assistant for macOS. Uses a LangChain ReAct agent with tools for PC orchestration and SRE test analysis. Fully local.

## Stack

- **Python 3.11+**
- **LangChain** — agent framework (`create_agent`, tool binding)
- **OpenAI-compatible API** (Ollama / llama.cpp / vLLM)
- **Textual** — TUI interface
- **pyautogui** — keyboard/mouse control

> **Platform:** macOS (primary) / Linux. Windows is not supported.

## Models

| Role | Model |
|------|-------|
| Demo (PC Orchestration) | `qwen3-coder-30b-a3b` |
| Core (SRE Analyzer) | `qwen3-coder-30b-a3b` |

Configure in `app/config.py`.

## Usage

```bash
python -m app          # Launch TUI (default)
python -m app --cli    # Launch CLI
```

### Demo — PC Orchestration
```
> show disk space
> what is 15 percent of 460
> open firefox and search for cats
> run uname -a on the remote PC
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

Copy `.env.example` to `.env` and configure your API endpoint:

```
ITSM_API_BASE=http://localhost:8082/v1
ITSM_API_KEY=ollama
ITSM_DEMO_MODEL=qwen3-coder-30b-a3b
ITSM_CORE_MODEL=qwen3-coder-30b-a3b
ITSM_SSH_HOST=    # optional, leave blank if unused (both host and user are required if configured)
ITSM_SSH_USER=
```

## Tools (LangChain Agent)

The agent decides which tool to call based on the user's request:

| Tool | Description |
|------|-------------|
| `run_local` | Execute shell commands on this machine |
| `run_remote` | Execute shell commands on a remote Linux PC via SSH |
| `calc` | Safe math evaluation (`+`, `-`, `*`, `/`, `%`, `**`, `abs()`, etc.) |
| `open_app` | Open an application by name |
| `search_browser` | Open browser and search |
| `type` | Type text at cursor |
| `press` | Press a keyboard key |
| `wait` | Pause for N seconds |

## Project Structure

```
itsm-agent/
├── app/
│   ├── __main__.py              # `python -m app` entry
│   ├── main.py                  # CLI interface
│   ├── tui.py                   # Textual TUI interface
│   ├── config.py                # API host, models, timeouts
│   ├── prompts.py               # LLM prompt templates
│   ├── models.py                # Dataclasses
│   ├── llm.py                   # LangChain ChatOpenAI client
│   ├── agent.py                 # Tool definitions + agent builder
│   ├── calculator.py            # Safe AST-based math evaluator
│   ├── orchestrator/
│   │   └── interpreter.py       # Agent invocation → OrchestrationResult
│   ├── sre/
│   │   ├── runner.py            # Run rblox
│   │   ├── analyzer.py          # Analyze output via LLM
│   │   └── logger.py            # Log to disk
│   └── logs/                    # Timestamped JSON logs
├── pyproject.toml               # Dependencies & metadata
└── README.md
```

## Architecture

1. User sends a command → CLI (`main.py`) or TUI (`tui.py`)
2. Agent (`agent.py`) built once per session with a LangChain `create_agent`
3. Agent calls tools as needed (shell commands, calc, browser, type/press, etc.)
4. Tool outputs returned in a stream; final LLM answer rendered in UI
5. TUI displays tool outputs (green) and final chat (white)
