"""What pls.yml becomes in memory: tasks and the project's config."""

from __future__ import annotations

from collections.abc import Callable  # not typing: Python loads this one anyway

TYPE_CHECKING = False  # not from typing: slow to import (docs/decisions.md)
if TYPE_CHECKING:
    from ..ui.console import Ui

FILENAME = "pls.yml"

# What a task shows: its output only on failure, everything on the real
# terminal, or everything as it happens with the progress bar below.
ON_ERROR, LIVE, STREAM = "on-error", "live", "stream"

ALWAYS = "always"  # when the last line is shown: always or ON_ERROR

SINGLE_TAKES = ("last", "first")  # these give one value, the others a list or number
DEFAULT_TAKE = "last"

BUILTIN = "built-in"  # origin of built-in tasks


class ConfigError(Exception):
    pass


# Plain classes, not dataclasses: importing dataclasses pulls in inspect, ast
# and dis, about 15 ms of the start (measured 20.12.2026, docs/decisions.md).


class Task:
    def __init__(
        self,
        name: str,
        origin: str,
        desc: str = "",
        action: Callable[[Config, Ui, list[str]], int] | None = None,
        summary: bool = True,
    ) -> None:
        self.name = name
        self.origin = origin  # file the task was defined in, relative to the project root
        self.desc = desc
        self.commands: list[str] = []
        self.deps: list[str] = []
        self.output = ON_ERROR
        self.shell = False
        self.sources: list[str] = []
        self.outputs: list[str] = []
        # Values pulled out of the output, name -> {match, take, equals, ...},
        # in the order of pls.yml (docs/design/report.md).
        self.report: dict[str, dict] = {}
        # Built-in tasks run Python code instead of commands:
        # action(config, ui, args) -> exit code.
        self.action = action
        # Is the last line shown on success, too? False for built-ins that only
        # show something (`pls timings`), where "✓ succeeded (took 0 ms)" under a
        # table is noise, and with `summary: on-error`. Failures always say so.
        self.summary = summary


class Config:
    def __init__(self, root: str, path: str, tasks: dict[str, Task]) -> None:
        self.root = root  # directory containing pls.yml; tasks run here
        self.path = path
        self.tasks = tasks
