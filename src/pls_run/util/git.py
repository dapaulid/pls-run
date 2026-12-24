"""Calling git, for the built-in tasks that need it (clean-all, release)."""

from __future__ import annotations

import subprocess

from .exitcodes import NOT_FOUND


def run(root: str, *args: str) -> subprocess.CompletedProcess[str]:
    """Runs git in `root` and collects its output. Without git the result looks
    like a failed command, so callers have only one kind of failure to handle."""
    try:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        message = "git not found; install it, https://git-scm.com"
        return subprocess.CompletedProcess(args, NOT_FOUND, "", message)


def run_live(root: str, *args: str) -> int:
    """Runs git on the real terminal, where it can ask questions; the exit code."""
    return subprocess.run(["git", *args], cwd=root, check=False).returncode
