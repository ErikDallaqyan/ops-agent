# ops-agent

LLM-powered ops assistant for macOS. Uses a LangChain agent loop with tools for PC orchestration, VM management, and SRE test analysis. Fully local.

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

Configure in `app/config.py`. See [Model notes](#model-notes) below — tool-call reliability varies noticeably between these.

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
OPS_API_BASE=http://localhost:8082/v1
OPS_API_KEY=ollama
OPS_MODEL=qwen2.5-coder:14b
OPS_SSH_HOST=    # Linux jump host IP/hostname
OPS_SSH_USER=    # SSH user on the jump host
OPS_VM_NAME=ops-vm       # QEMU/KVM VM name managed via virsh
OPS_VM_SSH_USER=          # SSH user inside the VM guest
OPS_VM_SSH_PORT=22
```

`OPS_SSH_HOST` + `OPS_SSH_USER` are required for remote/VM tools. `OPS_VM_SSH_USER` is required for VM tools.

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

> **Prerequisite:** The Linux host's SSH user needs passwordless sudo for `virsh`. Add to `/etc/sudoers.d/ops-virsh`:
> ```
> ero ALL=(ALL) NOPASSWD: /usr/bin/virsh
> ```

## Project Structure

```
ops-agent/
├── app/
│   ├── __main__.py              # entry point, launches TUI
│   ├── tui.py                   # Textual TUI interface
│   ├── config.py                # API host, models, timeouts, VM config
│   ├── prompts.py                # LLM prompt templates
│   ├── models.py                 # Dataclasses
│   ├── llm.py                    # LangChain ChatOpenAI client
│   ├── agent.py                  # Agent builder + stream loop (handles tool_calls, XML tags, JSON tool calls)
│   ├── calculator.py              # Safe AST-based math evaluator
│   ├── security.py                # Destructive command detection + confirmation flow
│   ├── session.py                 # Per-session state (pending commands, VM IP cache)
│   ├── history.py                 # Message history builder
│   ├── tools/
│   │   ├── base.py                # execute_local_safe, execute_remote, get_vm_ip, execute_vm
│   │   └── registry.py            # make_tools() — wires all tools with security gating
│   ├── orchestrator/
│   │   └── interpreter.py         # Agent invocation → OrchestrationResult
│   ├── sre/
│   │   ├── runner.py              # Run rblox
│   │   ├── analyzer.py            # Analyze output via LLM
│   │   └── logger.py              # Log to disk
│   └── logs/                      # Timestamped JSON logs
├── tests/
│   ├── test_agent.py               # VM tool tests, JSON parser tests
│   ├── test_security.py            # Destructive-command detection tests
│   ├── test_config.py
│   ├── test_calculator.py
│   ├── test_base_tools.py
│   ├── test_interpreter.py
│   └── test_tui_re.py
├── demo/
│   └── README.md                   # Demo requirements & walkthrough
├── pyproject.toml                  # Dependencies & metadata
├── .env.example                    # Environment variable template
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
7. Destructive commands go through a confirmation gate (`security.py`) — LLM must call `confirm()` after user approval. Enforcement lives in the tool functions themselves (`registry.py`), not just in the system prompt, so it holds even if the model ignores the prompt's instructions.

## Security model

`security.py` decides whether a command needs explicit user confirmation before running, on **any** target (`run_local`, `run_remote`, `run_vm`). This check is enforced in code, independent of what the LLM says it will do.

Covered:
- A fixed set of destructive base commands (`rm`, `mv`, `dd`, `shutdown`, `sudo`, `mount`, etc.)
- Shell chaining (`;`, `&&`, `||`), redirection, command substitution (`` ` ``, `$()`)
- Leading `KEY=value` environment-variable prefixes (`FOO=1 rm -rf ...`) — the base command is still detected
- Piping into an interpreter (`curl ... | bash`, `| sh`) — treated as destructive regardless of flags
- Per-subcommand handling for `docker`, `systemctl`, `brew`, `pip` (e.g. `systemctl status` is read-only and does not require confirmation; `systemctl stop` does)

**Known limitation:** the destructive-command list is a fixed allowlist of base commands. Anything not on it (e.g. `kubectl delete`, `terraform apply`, `git push --force`) executes without confirmation. This tool is scoped to personal-machine/VM administration, not a general-purpose sandbox — there is no jailing beyond the confirmation gate, and a compromised or adversarially prompted model has full shell access to every configured target.

## Model notes

Tool-call reliability was tested extensively against `qwen2.5-coder:14b`. Observed behavior worth knowing before relying on this model:

- Occasionally refuses or "cancels" a command conversationally without ever invoking the underlying tool — meaning the code-level confirmation gate never actually runs. This is hard to distinguish from a legitimate block just by reading the chat reply; check for a real `BLOCKED:`-prefixed tool call in the output, not just prose.
- Sometimes emits tool calls via non-native formats (`<function=...>` XML, JSON blocks in message content) instead of standard OpenAI `tool_calls` — `agent.py` has fallback parsers for this, but these paths only support single-argument tools (multi-arg tools like `file_transfer` can silently receive incomplete arguments if the model drifts into one of these formats).
- Historically defaulted to `rm -rf` even for single-file, non-recursive deletions; the system prompt has since been tightened to prefer plain `rm` for simple file deletions.

`qwen3-coder-30b-a3b` has not yet been benchmarked against the same test suite; if tool-call reliability matters more than staying on the smaller model, it (or a hosted API model) is worth comparing head-to-head using the same manual test sequences used during development.

## Known issues / open items

- **Multi-argument tool calls under model format drift** (see above) — not yet fixed, tracked for a future pass.
- **VM-target confirmation flow** has not been reliably exercised end-to-end in testing (no confirmed case yet of a real tool call reaching `run_vm` under a blocked/confirm sequence) — needs verification once VM access is available.
- Fixed-allowlist destructive-command detection (see [Security model](#security-model)) is a deliberate scope limitation, not a bug, but worth keeping in mind if this is ever exposed beyond a single trusted user.

If you find a case where a destructive command executes without a `BLOCKED` prompt, or where the agent's response doesn't match the command you actually sent, please treat it as a security-relevant bug report, not just a quality issue — the confirmation gate is the main safety boundary this tool relies on.