# itsm

LLM-powered PC orchestration and SRE test analysis agent. Fully local.

## Stack

- **Python**
- **OpenAI-compatible API** (llama.cpp / vLLM)
- **pyautogui** — PC control

## Models

| Role | Model |
|------|-------|
| Demo (PC Orchestration) | `qwen3-coder-30b-a3b` |
| Core (SRE Analyzer) | `llama3.3:70b` |

## Usage

```bash
python -m itsm [--tui]
```

### Demo — PC Orchestration
```
> demo: Open Notepad and type Hello World
> demo: Open Telegram and message Tom
```

### Core — SRE Analysis
```
> core:
```

## Project Structure

```
itsm/
├── __main__.py              # `python -m itsm` entry
├── main.py                  # CLI interface
├── tui.py                   # Textual TUI interface
├── config.py                # API host, models, timeouts
├── prompts.py               # LLM prompt templates
├── models.py                # Dataclasses
├── llm.py                   # Shared LLM client
├── orchestrator/
│   ├── interpreter.py       # NL → actions
│   └── executor.py          # Actions → PC control
├── sre/
│   ├── runner.py            # Run rblox
│   ├── analyzer.py          # Analyze output
│   └── logger.py            # Log to disk
└── logs/                    # Timestamped JSON logs
```
