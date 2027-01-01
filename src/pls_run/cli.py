"""Command line: pls [options] [task [args...]]

Options go before the task name; everything after it belongs to the task,
so `pls simulate --map 7` passes `--map 7` on without a `--`.
"""

from __future__ import annotations

import os
import sys

from . import __version__
from .config.loader import find, load
from .config.model import BUILTIN, FILENAME, Config, ConfigError
from .core.runner import Runner
from .ui.console import BOLD, CYAN, DIM, Ui
from .ui.terminal import utf8_when_piped
from .util.suggest import suggest

USAGE = f"""usage: pls [options] [task [args...]]

Runs a task from {FILENAME} (searched in this directory and its parents).
Without a task, lists all tasks. `pls init` writes a first {FILENAME}.

options:
  -v, --verbose   show all output live (normally only shown on failure)
  -f, --force     run even if the task is up to date
      --nice      low priority, and stop after 1 min (any command: pls nice COMMAND)
      --limit 5m  with --nice: stop later (or earlier: 30s)
  -l, --list      list tasks
  -V, --version   show the version
  -h, --help      show this help
"""


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    utf8_when_piped(sys.stdout)
    ui = Ui()

    verbose = force = nice = False
    limit_text = None
    position = 0
    while position < len(argv) and argv[position].startswith("-"):
        option = argv[position]
        if option in ("-v", "--verbose"):
            verbose = True
        elif option in ("-f", "--force"):
            force = True
        elif option == "--nice":
            nice = True
        elif option == "--limit":
            position += 1
            limit_text = argv[position] if position < len(argv) else ""
        elif option in ("-l", "--list"):
            pass  # listing is what happens without a task anyway
        elif option in ("-V", "--version"):
            print(f"pls {__version__}")
            return 0
        elif option in ("-h", "--help"):
            print(USAGE, end="")
            return 0
        else:
            ui.error(f"pls: unknown option {option}", hint=" (see pls -h)")
            return 2
        position += 1
    task_name = argv[position] if position < len(argv) else None
    args = argv[position + 1 :]
    if limit_text is not None and not nice:
        ui.error("pls: --limit only works together with --nice")
        return 2

    path = find(os.getcwd())
    if path is None and task_name != "nice":
        # Without pls.yml there is no project, and so no root for the
        # built-in tasks (clean in a strange directory could delete someone
        # else's build/). Only init works here, it makes the project.
        if task_name == "init":
            from .builtins import init  # lazy: only needed here

            return init.run(os.getcwd(), ui, args, found=None)
        ui.error(
            f"pls: no {FILENAME} here or in any parent directory", hint=" (pls init creates one)"
        )
        return 2
    try:
        # Any command can be nice, also outside of a project.
        config = load(path) if path else _only_nice()
        if task_name is None:
            show_list(config)
            return 0
        if task_name not in config.tasks:
            ui.error(
                f"pls: no task '{task_name}'",
                hint=suggest(task_name, config.tasks) + " (pls lists all)",
            )
            return 2
        if task_name == "nice" and config.tasks["nice"].origin == BUILTIN:
            from .builtins.nice import split_limit  # lazy: only needed here

            nice = True
            own_limit, args = split_limit(args)
            limit_text = limit_text if own_limit is None else own_limit
        limit = None
        if nice:
            from .core.nice import DEFAULT_LIMIT_S, Limit, parse_limit  # lazy, too

            try:
                limit = Limit(DEFAULT_LIMIT_S if limit_text is None else parse_limit(limit_text))
            except ValueError as e:
                ui.error(f"pls: {e}")
                return 2
        runner = Runner(config, ui, verbose=verbose, force=force, limit=limit)
        return runner.run(task_name, args)
    except ConfigError as e:
        ui.error(f"pls: {e}")
        return 2


def show_list(config: Config) -> None:
    path = config.path
    ui = Ui(sys.stdout)
    own = os.path.basename(path)
    width = max((len(n) for n in config.tasks), default=0)
    print(f"Tasks in {os.path.relpath(path).replace(os.sep, '/')}:")
    # Built-in tasks last: the project's own tasks matter more.
    ordered = sorted(config.tasks.values(), key=lambda t: t.origin == BUILTIN)
    for task in ordered:
        # Built-in tasks get a color of their own, only on the name; the
        # gray "(built-in)" says the same where there are no colors.
        look = CYAN if task.origin == BUILTIN else BOLD
        origin = "" if task.origin == own else ui.paint(f"  ({task.origin})", DIM)
        print(f"  {ui.paint(task.name.ljust(width), look)}  {task.desc}{origin}")
    print(ui.paint("\nRun one with: pls <task> [args...]", DIM))


def _only_nice() -> Config:
    from .builtins.tasks import nice_task  # lazy: only needed without a project

    return Config(os.getcwd(), "", {"nice": nice_task()})
