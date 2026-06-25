import sys
import threading
import time


class Spinner:
    def __init__(self, message: str = "Thinking"):
        self.message = message
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def __enter__(self):
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stop.set()
        if self._thread:
            self._thread.join()
        sys.stdout.write("\r" + " " * (len(self.message) + 6) + "\r")
        sys.stdout.flush()

    def _spin(self):
        dots = 0
        while not self._stop.wait(0.3):
            sys.stdout.write(f"\r  {self.message}{'.' * (dots % 4 + 1)}   ")
            sys.stdout.flush()
            dots += 1
