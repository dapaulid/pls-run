"""`pls nice COMMAND` and `pls --nice TASK`: a low priority and a time limit, so
that nothing keeps the computer busy longer than expected.

At the limit, pls interrupts itself as if somebody had pressed Ctrl+C. So every
task ends the way it does then, and only the last line is different.
"""

from __future__ import annotations

import signal
import sys
import threading

from ..util.process_tree import ProcessTree, lower_priority

DEFAULT_LIMIT_S = 60
LONGER_LIMIT_MIN = 5  # suggested after a timeout
UNITS_S = {"s": 1, "m": 60}


class Limit:
    def __init__(self, seconds: int = DEFAULT_LIMIT_S) -> None:
        self.seconds = seconds
        self.timed_out = False
        self._all_ended = True
        self._lock = threading.Lock()
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True
        self._tree: ProcessTree | None = None

    def start(self) -> None:
        """Call it in the main thread, before any command is started."""
        # A shell starts background commands with Ctrl+C ignored, and then
        # Python would ignore our own interrupt, too.
        signal.signal(signal.SIGINT, signal.default_int_handler)
        lower_priority()
        self._tree = ProcessTree()
        self._timer.start()

    def stop(self) -> None:
        """Everything is done. If the limit came first, KeyboardInterrupt is
        raised in here at the latest."""
        with self._lock:
            self._timer.cancel()

    def wait_until_ended(self) -> bool:
        """After a timeout: until the commands are really gone. False: some
        would not go."""
        self._timer.join()
        return self._all_ended

    def _expire(self) -> None:
        assert self._tree is not None  # because the timer runs
        with self._lock:
            if self._timer.finished.is_set():
                return  # stopped at the last moment
            self.timed_out = True
            # First the interrupt: otherwise the command would seem to have
            # failed by itself.
            if sys.platform == "win32":
                signal.raise_signal(signal.SIGINT)
            else:
                signal.pthread_kill(threading.main_thread().ident or 0, signal.SIGINT)
        self._all_ended = self._tree.end_children()


def parse_limit(text: str) -> int:
    """`90s` or `5m` in seconds; ValueError says what is wrong."""
    number, unit = text[:-1], text[-1:]
    if not (number.isascii() and number.isdigit() and int(number) and unit in UNITS_S):
        raise ValueError(f"--limit needs a time like 90s or 5m (got '{text}')")
    return int(number) * UNITS_S[unit]


def shown(seconds: int) -> str:
    return f"{seconds} s" if seconds % 60 else f"{seconds // 60} min"


def longer(seconds: int) -> str:
    """A limit to try next, as one types it."""
    return f"{max(LONGER_LIMIT_MIN, 2 * seconds // 60)}m"
