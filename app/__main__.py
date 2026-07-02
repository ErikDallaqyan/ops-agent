import os
import sys

venv_python = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "venv", "bin", "python3"))
if sys.executable != venv_python and os.path.isfile(venv_python):
    try:
        os.execv(venv_python, [venv_python, "-m", "app", *sys.argv[1:]])
    except OSError as e:
        print(f"Warning: could not switch to venv python ({e}), continuing with current interpreter.", file=sys.stderr)


def run() -> None:
    from app.main import main

    if any(arg == "--cli" for arg in sys.argv):
        main()
    else:
        from app.tui import run_tui
        run_tui()


if __name__ == "__main__":
    run()
