"""Splitting command lines into arguments, the same way on every platform.

We deliberately do not use shlex: in POSIX mode it treats backslashes as
escapes, which breaks Windows paths, and its non-POSIX mode keeps the quotes.
Our rules are simple and identical everywhere:

* whitespace separates arguments,
* '...' and "..." group text into one argument and are removed,
* there are no escape characters (a backslash is just a backslash).
"""

from __future__ import annotations

import os
import shlex
import subprocess


class SplitError(ValueError):
    pass


def split(line: str) -> list[str]:
    args: list[str] = []
    current: list[str] = []
    in_arg = False
    quote = ""
    for ch in line:
        if quote:
            if ch == quote:
                quote = ""
            else:
                current.append(ch)
        elif ch in "'\"":
            quote = ch
            in_arg = True  # '' is a valid (empty) argument
        elif ch.isspace():
            if in_arg:
                args.append("".join(current))
                current = []
                in_arg = False
        else:
            current.append(ch)
            in_arg = True
    if quote:
        raise SplitError(f"unclosed {quote} in: {line}")
    if in_arg:
        args.append("".join(current))
    return args


def quote_for_shell(args: list[str]) -> str:
    """Quote extra arguments for appending to a shell command line."""
    if os.name == "nt":
        return subprocess.list2cmdline(args)
    return shlex.join(args)
