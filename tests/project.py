"""A project in a temp folder, to run pls on (as a process of its own)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")

# Date and time at the end of every summary line.
TIMESTAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"

# Commands in the tests use this Python, quoted so spaces in its path work.
PY = '"' + sys.executable.replace("\\", "/") + '"'


class Project:
    def __init__(self, files: str | dict[str, str]) -> None:
        """`files` by name, or just the text of pls.yml."""
        if isinstance(files, str):
            files = {"pls.yml": files}
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for name, text in files.items():
            self.write(name, text)

    def write(self, name: str, text: str) -> None:
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).replace("PY", PY))

    def pls(self, *args: str, **env_overrides: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1", **env_overrides)
        return subprocess.run(
            [sys.executable, "-m", "pls_run", *args],
            cwd=self.dir,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            # Never a console as stdin: in a terminal (pls -v test) clean-all
            # would ask, invisibly, and wait forever.
            stdin=subprocess.DEVNULL,
        )

    def close(self) -> None:
        self.tmp.cleanup()
