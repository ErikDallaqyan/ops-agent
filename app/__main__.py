import sys

from app.tui import run_tui


def run() -> None:
    from app.main import main

    if "--cli" in sys.argv:
        main()
    else:
        run_tui()


if __name__ == "__main__":
    run()
