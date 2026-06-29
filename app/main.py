from app.models import Srerun, ActionType
from app.orchestrator.interpreter import interpret
from app.orchestrator.executor import execute
from app.prompts import INTERPRETER_SYSTEM_PROMPT, ANALYZER_SYSTEM_PROMPT
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run
from app.spinner import Spinner


DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"


def handle_demo(command: str, history: list[dict] | None = None) -> None:
    original_cmd = command[len(DEMO_PREFIX):].strip()
    max_retries = 3

    for attempt in range(max_retries):
        cmd = original_cmd if attempt == 0 else (
            f"The original command was: '{original_cmd}'. "
            f"The following actions failed: {errors}. "
            "Please suggest corrected or alternative actions."
        )
        with Spinner():
            result = interpret(cmd, history)
        if not result.success:
            print(f"  {result.error}")
            return

        if history is not None and result.raw_response:
            history.append({"role": "user", "content": cmd})
            history.append({"role": "assistant", "content": result.raw_response})

        for action in result.actions:
            if action.type == ActionType.CHAT:
                print(f"  {action.target}")

        successes, errors = execute(result)

        for s in successes:
            display = s.split(": ", 1)[-1] if ": " in s else s
            if len(display) > 1000:
                display = display[:1000] + "..."
            print(f"  {display}")

        if history is not None:
            result_parts = []
            if successes:
                result_parts.extend(successes)
            if errors:
                result_parts.append(f"ERRORS: {'; '.join(errors)}")
            if result_parts:
                history.append({"role": "system", "content": "\n".join(result_parts)})

        if not result.actions and not errors and result.raw_response:
            raw = result.raw_response.strip()
            if not (raw.startswith("{") or raw.startswith("[")):
                print(f"  {raw}")

        for err in errors:
            print(f"  Failed: {err}")

        if not errors:
            return
        if attempt < max_retries - 1:
            print(f"  Retrying... ({attempt + 1}/{max_retries - 1})")

    print(f"  Could not complete after {max_retries} attempts.")


def handle_core() -> None:
    print(f"\n  Running rblox...")
    run = run_rblox()
    print(f"  rblox finished (exit={run.return_code}, {run.duration_seconds:.1f}s)")

    with Spinner("Analyzing"):
        analysis = analyze(run)

    srerun = Srerun(run=run, analysis=analysis)
    path = log_run(srerun)
    print(f"  Logged to: {path}")

    if analysis:
        print(f"\n  Analysis:")
        print(f"    Summary: {analysis.summary}")
        if analysis.failed_tests:
            print(f"    Failed tests:")
            for t in analysis.failed_tests:
                print(f"      - {t}")
        if analysis.failure_reasons:
            print(f"    Reasons:")
            for r in analysis.failure_reasons:
                print(f"      - {r}")
        if analysis.investigation_steps:
            print(f"    Investigate:")
            for s in analysis.investigation_steps:
                print(f"      - {s}")
        print(f"    Passed: {'Yes' if analysis.passed else 'No'}")
    else:
        print(f"  Analysis failed or returned no data.")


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
            handle_demo(line, history)
        elif line.startswith(CORE_PREFIX):
            handle_core()
        else:
            handle_demo(f"{DEMO_PREFIX} {line}", history)


if __name__ == "__main__":
    main()
