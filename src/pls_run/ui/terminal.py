"""What we are connected to: a terminal or a pipe, and what it can do."""

from __future__ import annotations

import io
import os
import sys

TYPE_CHECKING = False  # not from typing: slow to import (docs/decisions.md)
if TYPE_CHECKING:
    from typing import TextIO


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


def enable_windows_ansi(stream: TextIO) -> bool:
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
