"""pls nice: any command with a low priority and a time limit.

Only runs the command: the limit belongs to the runner, as for `pls --nice TASK`
(core/nice.py).
"""

from __future__ import annotations

import shutil
import subprocess

from ..config.model import Config
from ..core.runner import stop
from ..ui.console import Ui
from ..util.exitcodes import NOT_FOUND

USAGE = "usage: pls nice [--limit 5m] COMMAND [ARGS...]"


def split_limit(args: list[str]) -> tuple[str | None, list[str]]:
    """The value of --limit, if there is one, and the command."""
    if args[:1] == ["--limit"]:
        return (args[1] if len(args) > 1 else ""), args[2:]
    return None, args


def nice(config: Config, ui: Ui, args: list[str]) -> int:
    if not args or args[0].startswith("-"):
        ui.error(f"pls nice: {'unknown option ' + args[0] if args else 'no command'} ({USAGE})")
        return 2
    name = args[0]
    if name in config.tasks:
        # Some tasks are called like a program (`test`), which would run instead.
        ui.error(f"pls nice: '{name}' is a task", hint=f" (run it with: pls --nice {name})")
        return 2
    program = shutil.which(name)
    if program is None:
        ui.error(f"command not found: {name}")
        return NOT_FOUND
    # In the current folder and on the real terminal, as if typed without pls.
    proc = subprocess.Popen([program, *args[1:]])
    try:
        return proc.wait()
    except KeyboardInterrupt:
        stop(proc)
        raise
