# Demo Requirements

## Environment

| Requirement | Details |
|-------------|---------|
| macOS | Any recent version (Tested on Sequoia 15.x) |
| Python | >= 3.11 |
| SSH keys | Key-based auth configured for `ITSM_SSH_USER@ITSM_SSH_HOST` |
| SSH ProxyJump | SSH key forwarded to allow `-J` hop into VM |
| virsh sudo | Passwordless sudo for `virsh` on Linux host (`/etc/sudoers.d/itsm-virsh`) |
| Virtual environment | `.venv/` or `venv/` with all Python dependencies installed |

## Programs

| Program | Where | Purpose |
|---------|-------|---------|
| `python3` | Mac | Run the agent (itsm-agent) |
| `ssh` | Mac + Linux host | Remote access to Linux host and VM |
| `rsync` | Mac | File transfer to VM via ProxyJump |
| `sudo virsh` | Linux host | Discover VM IP (`domifaddr`) and manage VM |
| `pytest` | Mac | Run the project test suite |

## Tests

| Suite | Command | Location |
|-------|---------|----------|
| Agent tests | `python -m pytest tests/test_agent.py -v` | `tests/test_agent.py` |
| Tool tests | `python -m pytest tests/test_base_tools.py -v` | `tests/test_base_tools.py` |
| Calculator tests | `python -m pytest tests/test_calculator.py -v` | `tests/test_calculator.py` |
| All tests | `python -m pytest tests/ -v` | `tests/` |

## Scripts

No standalone scripts required. The agent handles everything through its tools:

| Tool | Purpose |
|------|---------|
| `run_local` | Execute commands on the Mac (file counting, file creation, pytest) |
| `run_remote` | Execute commands on the Linux host (VM IP discovery via virsh) |
| `run_vm` | Execute commands inside the VM (verify transferred files) |
| `file_transfer` | Transfer files from Mac to VM via rsync + SSH ProxyJump |

## Demo Walkthrough

1. **Create requirements document** — Agent calls `run_local` to write this file
2. **Count Projects files** — Agent calls `run_local("find ~/Projects -type f | wc -l")`
3. **Save count to file** — Agent calls `run_local("echo ... | tee /tmp/projects-count.txt")`
4. **Transfer to VM** — Agent calls `file_transfer(source="/tmp/projects-count.txt", destination="/home/ero/")`
5. **Verify on VM** — Agent calls `run_vm("cat /home/ero/projects-count.txt")`
6. **Run project tests** — Agent calls `run_local("python -m pytest tests/ -v")`
