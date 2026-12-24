"""Text for the terminal: cutting to a width, times."""

from __future__ import annotations

import math

CSI = "\033["  # starts every escape sequence for the terminal
RESET = CSI + "0m"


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
