import sys

from app.models import Srerun
from app.orchestrator.interpreter import interpret
from app.orchestrator.executor import execute
from app.sre.runner import run_rblox
from app.sre.analyzer import analyze
from app.sre.logger import log_run
from app.spinner import Spinner


DEMO_PREFIX = "demo:"
CORE_PREFIX = "core:"


def handle_demo(command: str) -> None:
    cmd = command[len(DEMO_PREFIX):].strip()
    with Spinner():
        result = interpret(cmd)
    if not result.success:
        print(f"  {result.error}")
        return
    successes, errors = execute(result)
    for s in successes:
        print(f"  {s}")
    for err in errors:
        print(f"  Failed: {err}")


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
    print("  help               Show this help")
    print("  exit               Exit")
    print()


def main() -> None:
    print("LLM PC Orchestration & SRE Test Analyzer")
    print("Type 'help' for commands, 'exit' to quit.")
    print()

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
        elif line.startswith(DEMO_PREFIX):
            handle_demo(line)
        elif line.startswith(CORE_PREFIX):
            handle_core()
        else:
            handle_demo(f"{DEMO_PREFIX} {line}")


if __name__ == "__main__":
    main()
