"""Terminal output: colors, symbols, the live status line."""

from __future__ import annotations

import io
import math
import os
import shutil
import sys
import threading

TYPE_CHECKING = False  # not from typing: slow to import (docs/decisions.md)
if TYPE_CHECKING:
    from typing import TextIO

CSI = "\033["  # starts every escape sequence for the terminal
# Colors and styles for Ui.paint. For messages use Ui.error, warning and note.
GREEN, RED, YELLOW, CYAN, DIM, BOLD = "32", "31", "33", "36", "2", "1"
MAX_PROGRESS = 0.99  # a running task is never shown as done
RESET = CSI + "0m"
BAR_WIDTH = 20

YES = ("y", "yes", "j", "ja")  # answers to a question, English and German

# The cursor waits at the start of the status line, not at its end. When the
# terminal gets narrower, it wraps the line onto several rows, but the cursor
# stays at its start, and erasing from there to the end of the screen gets them
# all. No arithmetic with the width: while the user drags the window edge, the
# width we read is already out of date (docs/decisions.md).
ERASE_STATUS = f"\r{CSI}J"
# For the same reason a status line that is too long after all must be cut by
# the terminal, not continued on a second row.
NO_WRAP, WRAP = f"{CSI}?7l", f"{CSI}?7h"


# --- Public API ---------------------------------------------------------------


class Ui:
    def __init__(self, stream: TextIO | None = None) -> None:
        self.out = stream or sys.stderr
        utf8_when_piped(self.out)
        self.tty = is_terminal(self.out)
        self.color = self._want_color()
        self.ok, self.fail, self.warn = self._symbols()
        self.full, self.empty = self._bar_chars()
        self._status_shown = False
        # For output: stream, where a reader thread writes the command's
        # output while the main thread redraws the status line.
        self._lock = threading.Lock()
        self._line_start = True  # False: a half line of output is on screen

    def progress(self, elapsed: float, expected: float | None) -> str:
        """`━━━━━━━━━━━━──────── 56%  ETA 5.8 s`, or only the elapsed time when
        there is no earlier run. The bar comes first so that it stays in place
        while the numbers change width. The remaining time is what an impatient
        user wants to know (Dani). Never above 99% while running: under load
        (say another Claude at work) runs take 3 to 5 times as long."""
        # Every variant is padded to a fixed width, so that the command after
        # it does not move when a number gains a digit (Dani). Only the switch
        # to "longer than usual" moves it, once.
        if not expected:
            return duration(elapsed).ljust(len("59:59 min"))
        fraction = min(elapsed / expected, MAX_PROGRESS)
        filled = int(BAR_WIDTH * fraction)
        bar = self.paint(self.full * filled, CYAN) + self.paint(
            self.empty * (BAR_WIDTH - filled), DIM
        )
        if elapsed > expected:
            rest = f"longer than usual, {whole_seconds(elapsed)} so far"
            rest = rest.ljust(len("longer than usual, 59:59 min so far"))
        else:
            rest = f"ETA {whole_seconds(expected - elapsed)}".ljust(len("ETA 59:59 min"))
        return f"{bar} {int(100 * fraction):>2}%  {rest}"

    def paint(self, text: str, *codes: str) -> str:
        if not self.color or not codes:
            return text
        return f"{CSI}{';'.join(codes)}m{text}{RESET}"

    def line(self, text: str = "") -> None:
        self.clear_status()
        self._write(text + "\n")

    # Messages: callers say what it is, how it looks is decided only here.

    def error(self, text: str, hint: str = "") -> None:
        """Something went wrong. `hint` says what to do, in the normal color."""
        self.line(self.paint(text, RED) + hint)

    def warning(self, text: str) -> None:
        """It goes on, but the user should know."""
        self.line(self.paint(text, YELLOW))

    def note(self, text: str) -> None:
        """Good to know, nothing to do."""
        self.line(self.paint(text, DIM))

    def status(self, text: str) -> None:
        """A single line that is overwritten in place (only on a terminal)."""
        if not self.tty:
            return
        with self._lock:
            # After a half line of output (a prompt, a counter with \r) the
            # status would land behind it, and clearing it would erase it.
            # So the bar waits for the end of that line.
            if not self._line_start:
                return
            width = shutil.get_terminal_size((80, 20)).columns - 1
            self._write(ERASE_STATUS + NO_WRAP + clip(text, width) + WRAP + "\r")
            self._status_shown = True

    def clear_status(self) -> None:
        if self._status_shown:
            self._write(ERASE_STATUS)
            self._status_shown = False

    def echo(self, text: str) -> None:
        """Output of a command (output: stream): it goes to stdout above the
        status line, which is cleared first and redrawn by the next tick."""
        if not text:
            return
        with self._lock:
            self.clear_status()
            if os.name == "nt" and CSI in text:
                _enable_windows_ansi(sys.stdout)  # the child may have switched it off
            sys.stdout.write(text)
            sys.stdout.flush()
            self._line_start = text.endswith("\n")

    def end_echo(self) -> None:
        """After the command: finish a half line, so the summary gets its own."""
        with self._lock:
            if not self._line_start:
                sys.stdout.write("\n")
                sys.stdout.flush()
            self._line_start = True

    def confirm(self, question: str, enter_means_yes: bool = False) -> bool:
        """Asks on the terminal; anything but a clear yes is a no, and Enter alone
        is what the caller says. Callers check interactive() first and say what
        to do without a terminal."""
        self.out.write(f"{question} {'[Y/n]' if enter_means_yes else '[y/N]'} ")
        self.out.flush()
        try:
            answer = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            return False  # Ctrl+C or no input at a question: rather not
        return answer in YES or (enter_means_yes and not answer)

    def _want_color(self) -> bool:
        if os.environ.get("NO_COLOR"):
            return False
        if os.environ.get("FORCE_COLOR") or os.environ.get("GITHUB_ACTIONS"):
            _enable_windows_ansi(self.out)
            return True
        return self.tty and _enable_windows_ansi(self.out)

    def _symbols(self) -> tuple[str, str, str]:
        try:
            # U+FE0E asks for the plain text form of ⚠: without it Windows
            # Terminal draws a wide emoji that covers the following space.
            warn = "⚠︎"
            ("✓✗" + warn).encode(self.out.encoding or "ascii")
            return "✓", "✗", warn
        except (UnicodeEncodeError, LookupError):
            return "OK", "X", "!"

    def _bar_chars(self) -> tuple[str, str]:
        # A thin line, Dani's choice (20.12.2026): full blocks showed a black
        # seam where the filled part meets the empty one. Without colors both
        # parts need their own character.
        try:
            "━─".encode(self.out.encoding or "ascii")
            return "━", ("━" if self.color else "─")
        except (UnicodeEncodeError, LookupError):
            return "#", "-"

    def _write(self, text: str) -> None:
        # Child processes share our console and may switch ANSI processing
        # off again when they exit (git does in cmd.exe). So on a Windows
        # console we switch it on before every write; that costs microseconds.
        if os.name == "nt" and self.tty and CSI in text:
            _enable_windows_ansi(self.out)
        self.out.write(text)
        self.out.flush()


def clip(text: str, width: int) -> str:
    """Cut to `width` visible characters. Color codes (ESC [ ... m) take no
    room and must not be cut in half, so we step over them. By hand rather
    than with `re`, which would add 11 ms to every start."""
    pieces = []  # (is_code, text)
    i = 0
    while i < len(text):
        if text.startswith(CSI, i):
            end = text.find("m", i) + 1 or len(text)
            pieces.append((True, text[i:end]))
        else:
            end = text.find(CSI, i)
            end = len(text) if end < 0 else end
            pieces.append((False, text[i:end]))
        i = end
    if sum(len(piece) for code, piece in pieces if not code) <= width:
        return text
    out, room = [], width - 1  # one for the "…"
    for code, piece in pieces:
        if not code:
            piece = piece[:room]
            room -= len(piece)
        out.append(piece)
    return "".join(out) + "…" + (RESET if CSI in text else "")


def utf8_when_piped(stream: TextIO) -> None:
    """Piped output is read by tools that expect UTF-8 (Git Bash, CI, Claude);
    Python on Windows would use the ANSI code page there. A real console
    gets Unicode from Python anyway. Never crash on an unknown character."""
    if not isinstance(stream, io.TextIOWrapper):
        return  # replaced by a test, say; nothing to configure
    try:
        if is_terminal(stream):
            stream.reconfigure(errors="replace")
        else:
            stream.reconfigure(encoding="utf-8", errors="replace")
    except ValueError:
        pass  # already closed: there is nothing left to write either


def interactive() -> bool:
    """Can a person answer a question on stdin?

    On Windows, isatty() is also true for NUL (stdin=DEVNULL), so we
    additionally ask the console itself."""
    if not is_terminal(sys.stdin):
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt

        mode = ctypes.c_uint32()
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except Exception:  # noqa: BLE001 (whatever goes wrong here must not stop pls)
        return False


def is_terminal(stream: TextIO) -> bool:
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


def whole_seconds(seconds: float) -> str:
    """For times that change while you watch: tenths flicker too much (Dani).
    Rounded up, so that a running task never shows 0 s left."""
    whole = max(1, math.ceil(seconds))
    return f"{whole} s" if whole < 60 else f"{whole // 60}:{whole % 60:02d} min"


def duration(seconds: float) -> str:
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes}:{rest:02d} min"


# --- Internals ----------------------------------------------------------------


def _enable_windows_ansi(stream: TextIO) -> bool:
    """Windows consoles need a flag before they interpret ANSI colors."""
    if os.name != "nt":
        return True
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(
            kernel32.SetConsoleMode(handle, mode.value | ENABLE_VIRTUAL_TERMINAL_PROCESSING)
        )
    except Exception:  # noqa: BLE001 (whatever goes wrong here must not stop pls)
        return False
