import re

from app.config import config
from app.models import Srerun, ActionType
from app.orchestrator.interpreter import interpret, is_tool_call, strip_shell_prompt, strip_non_english_prefix
from app.prompts import INTERPRETER_SYSTEM_PROMPT, ANALYZER_SYSTEM_PROMPT
from app.session import SessionState
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run
from app.spinner import Spinner


DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"


def _trim_history(history: list[dict]) -> list[dict]:
    if len(history) > config.conversation_max_entries:
        history[:] = history[-config.conversation_max_entries:]
    total = 0
    for i in range(len(history) - 1, -1, -1):
        total += len(history[i].get("content", ""))
        if total > config.conversation_max_chars:
            history[:] = history[i + 1:]
            break
    return history


def _append_tool_history(history: list[dict], tool_outputs: list[str]) -> None:
    if not tool_outputs:
        return
    parts = []
    for output in tool_outputs:
        if len(output) > 1000:
            output = output[:1000] + "\n[truncated]"
        parts.append(output)
    history.append({"role": "tool", "content": "\n".join(parts)})
    _trim_history(history)


_DELETE_RE = re.compile(
    r'(?:delete|remove|erase|clear|empty|trash)\s+(?:(?:all|every)\s+)?'
    r'(?:files?\s+(?:in|from|inside)\s+)?'
    r'(.+)',
    re.IGNORECASE,
)


def _construct_command(text: str) -> str | None:
    m = _DELETE_RE.match(text.strip())
    if m:
        path = m.group(1).strip().rstrip(".,!?")
        if path.startswith("~/") or path.startswith("/") or path.startswith("."):
            return f"rm -rf {path}"
    return None


def _confirm_from_session(session: SessionState, history: list[dict] | None) -> bool:
    from app.tools.base import execute_local_safe, execute_remote
    if not session.pending_command:
        return False
    cmd = session.pending_command
    is_remote = session.pending_is_remote
    session.pending_command = None
    session.pending_is_remote = False
    out = execute_remote(cmd) if is_remote else execute_local_safe(cmd)
    if history is not None:
        history.append({"role": "user", "content": f"confirm: {cmd}"})
        history.append({"role": "assistant", "content": out})
    print(f"  {out}")
    return True


def _run_direct_command(cmd: str, session: SessionState, history: list[dict] | None) -> bool:
    from app.security import _needs_confirmation
    from app.tools.base import execute_local_safe
    if not _needs_confirmation(cmd):
        out = execute_local_safe(cmd)
        if history is not None:
            history.append({"role": "user", "content": cmd})
            history.append({"role": "assistant", "content": out})
        print(f"  {out}")
        return True
    session.pending_command = cmd
    session.pending_is_remote = False
    print("  BLOCKED: This command modifies the filesystem or system state.")
    print("  Type 'confirm' to proceed.")
    return True


def handle_demo(command: str, history: list[dict] | None = None,
                session: SessionState | None = None) -> None:
    original_cmd = command[len(DEMO_PREFIX):].strip()
    max_retries = 3

    if session and original_cmd.strip().lower() == "confirm":
        if _confirm_from_session(session, history):
            return
        print("  No command pending confirmation.")
        return

    constructed = _construct_command(original_cmd)
    if constructed and session:
        _run_direct_command(constructed, session, history)
        return

    for attempt in range(max_retries):
        cmd = original_cmd
        with Spinner():
            result = interpret(cmd, history, session)
        if not result.success:
            has_partial = bool(result.tool_outputs or (result.actions and any(a.type == ActionType.CHAT for a in result.actions)))
            if result.raw_response or has_partial:
                print(f"  {result.error}")
                break
            print(f"  {result.error}")
            if attempt < max_retries - 1:
                continue
            break

        if history is not None and result.raw_response:
            history.append({"role": "user", "content": cmd})
            history.append({"role": "assistant", "content": result.raw_response})

        for output in result.tool_outputs:
            display = output[:1000] + "..." if len(output) > 1000 else output
            print(f"  {display}")

        for action in result.actions:
            if action.type == ActionType.CHAT:
                clean = strip_non_english_prefix(strip_shell_prompt(action.target))
                if clean:
                    print(f"  {clean}")

        if history is not None:
            _append_tool_history(history, result.tool_outputs)

        if not result.actions and not result.tool_outputs and result.raw_response:
            raw = result.raw_response.strip()
            if not is_tool_call(raw):
                raw = strip_non_english_prefix(strip_shell_prompt(raw))
                if raw:
                    print(f"  {raw}")

        break
    else:
        print(f"  Could not complete after {max_retries} attempts.")


def handle_core() -> None:
    print("\n  Running rblox...")
    run = run_rblox()
    print(f"  rblox finished (exit={run.return_code}, {run.duration_seconds:.1f}s)")

    with Spinner("Analyzing"):
        analysis = analyze(run)

    srerun = Srerun(run=run, analysis=analysis)
    path = log_run(srerun)
    print(f"  Logged to: {path}")

    if analysis:
        print("\n  Analysis:")
        print(f"    Summary: {analysis.summary}")
        if analysis.failed_tests:
            print("    Failed tests:")
            for t in analysis.failed_tests:
                print(f"      - {t}")
        if analysis.failure_reasons:
            print("    Reasons:")
            for r in analysis.failure_reasons:
                print(f"      - {r}")
        if analysis.investigation_steps:
            print("    Investigate:")
            for s in analysis.investigation_steps:
                print(f"      - {s}")
        print(f"    Passed: {'Yes' if analysis.passed else 'No'}")
    else:
        print("  Analysis failed or returned no data.")


def print_help() -> None:
    print("LLM PC Orchestration & SRE Test Analyzer")
    print()
    print("Commands:")
    print(f"  {DEMO_PREFIX} <command>    Run PC orchestration (e.g. '{DEMO_PREFIX} Open Notepad')")
    print(f"  {CORE_PREFIX}              Run rblox and analyze results")
    print("  prompt            Show LLM prompts")
    print("  help               Show this help")
    print("  exit               Exit")
    print()


def print_prompts() -> None:
    print("\n=== INTERPRETER SYSTEM PROMPT ===\n")
    print(INTERPRETER_SYSTEM_PROMPT)
    print("\n=== ANALYZER SYSTEM PROMPT ===\n")
    print(ANALYZER_SYSTEM_PROMPT)


def main() -> None:
    print("LLM PC Orchestration & SRE Test Analyzer")
    print("Type 'help' for commands, 'exit' to quit.")
    print()

    history: list[dict] = []
    session = SessionState()

    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not line:
            continue

        if line == "exit":
            break
        elif line == "help":
            print_help()
        elif line == "prompt":
            print_prompts()
        elif line.startswith(DEMO_PREFIX):
            handle_demo(line, history, session)
        elif line.startswith(CORE_PREFIX):
            handle_core()
        else:
            handle_demo(f"{DEMO_PREFIX} {line}", history, session)


if __name__ == "__main__":
    main()
