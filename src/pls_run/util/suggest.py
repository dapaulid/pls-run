"""Suggestions for mistyped names."""

from __future__ import annotations

import difflib
from collections.abc import Iterable


def suggest(word: object, options: Iterable[str]) -> str:
    match = difflib.get_close_matches(str(word), list(options), n=1)
    return f" (did you mean '{match[0]}'?)" if match else ""
