"""Built-in tasks, available in every project.

A project overrides one by defining a task of the same name in pls.yml.

Convention: everything a project generates goes into build/. That is why
`clean` needs no list of what to delete.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Callable

from ..config.model import BUILTIN, FILENAME, Config, Task
from ..config.parse_cache import CONFIG_CACHE
from ..ui.console import BOLD, CYAN, DIM, YELLOW, Ui
from ..ui.terminal import interactive
from ..util import git
from ..util.state import STATE_DIR

BUILD_DIR = "build"
TIMINGS_ROWS = 10  # shown by `pls timings` without a number


TIMINGS_BAR = 20  # width of the bar in `pls timings`


# --- Public API ---------------------------------------------------------------


def builtin_tasks() -> list[Task]:
    return [
        nice_task(),
        Task(
            name="clean",
            origin=BUILTIN,
            action=clean,
            desc=f"delete {BUILD_DIR}/ (where all generated files go)",
        ),
        Task(
            name="clean-all",
            origin=BUILTIN,
            action=clean_all,
            desc="delete everything git ignores, like a fresh checkout (asks first; -y: don't ask)",
        ),
        Task(
            name="install",
            origin=BUILTIN,
            action=_install,
            desc="install dependencies, and the project's command on PATH "
            "(editable; -n: only show)",
        ),
        Task(
            name="push",
            origin=BUILTIN,
            action=_push,
            desc="git push, then wait for the GitHub Actions and show the result",
        ),
        Task(
            name="ci",
            origin=BUILTIN,
            action=_ci,
            desc="wait for the GitHub Actions of the current commit and show the result",
        ),
        Task(
            name="release",
            origin=BUILTIN,
            action=_release,
            desc="tag the version from CHANGELOG.md, push main, tag and release branch "
            "(asks first)",
        ),
        Task(
            name="init",
            origin=BUILTIN,
            action=_init,
            summary=False,
            desc=f"write a first {FILENAME} here (npm scripts, Python tests, check)",
        ),
        Task(
            name="timings",
            origin=BUILTIN,
            action=timings,
            summary=False,
            desc="slowest tasks from earlier runs "
            "([N] [TASK] [--min SECONDS], default 10 over 1 s; --reset [TASK])",
        ),
    ]


def nice_task() -> Task:
    return Task(
        name="nice",
        origin=BUILTIN,
        action=_nice,
        # Called again and again, and the output of the command says it all.
        summary=False,
        desc="run any command with low priority, stopped after 1 min "
        "([--limit 5m] COMMAND; for a task: pls --nice TASK)",
    )


def timings(config: Config, ui: Ui, args: list[str]) -> int:
    from ..core.timings import TABLE_MIN_S, reset, table  # lazy: only needed here

    usage = "usage: [N] [TASK] [--min SECONDS], or --reset [TASK]"
    limit, prefix, min_seconds, resetting = None, "", None, False
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        try:
            if arg == "--min":
                min_seconds = float(rest.pop(0))
            elif arg == "--reset":
                resetting = True
            elif arg.isdigit():
                limit = int(arg)
            elif not arg.startswith("-") and not prefix:
                prefix = arg
            else:
                raise ValueError
        except (ValueError, IndexError):
            ui.error(f"pls timings: unexpected {arg} ({usage})")
            return 2
    if resetting:
        if limit is not None or min_seconds is not None:
            # "--reset --min 5" could mean "only the slow ones"; better refuse
            # than forget more than meant.
            ui.error(f"pls timings: --reset takes only a task name ({usage})")
            return 2
        try:
            gone = reset(config.root, prefix)
        except OSError as e:
            ui.error(f"pls timings: could not write: {e}")
            return 1
        if not gone:
            ui.note("nothing to reset" + (f" (no task starts with {prefix})" if prefix else ""))
        elif prefix:
            ui.line(f"reset timings of {len(gone)} task(s): {', '.join(gone)}")
        else:
            ui.line(f"reset timings of {len(gone)} task(s)")
        return 0
    limit = TIMINGS_ROWS if limit is None else limit
    min_seconds = TABLE_MIN_S if min_seconds is None else min_seconds
    rows, below = table(config.root, prefix, min_seconds)
    shown, beyond = rows[:limit], rows[limit:]
    if shown:
        _timings_table(ui, shown)
    notes = []
    if beyond:
        notes.append(f"{len(beyond)} more, show them with: pls timings {len(rows)}")
    if below:
        notes.append(f"{below} more under {min_seconds:g} s, show them with --min 0")
    if not rows and not below:
        notes.append("no timings yet: they are kept after each successful run")
    for note in notes:
        ui.note(f"({note})")
    return 0


def clean(config: Config, ui: Ui, args: list[str]) -> int:
    if args:
        ui.error(f"pls clean: takes no arguments (got {' '.join(args)})")
        return 2
    path = os.path.join(config.root, BUILD_DIR)
    if not os.path.isdir(path):
        ui.note(f"nothing to clean ({BUILD_DIR}/ does not exist)")
        return 0
    _remove_tree(path)
    ui.line(f"removed {BUILD_DIR}/")
    return 0


def clean_all(config: Config, ui: Ui, args: list[str]) -> int:
    """git clean -fdX: removes ignored files (build output, node_modules, but
    also .env and local settings). Untracked files that are not ignored stay:
    they are probably work in progress."""
    yes = False
    for arg in args:
        if arg in ("-y", "--yes"):
            yes = True
        else:
            ui.error(f"pls clean-all: unknown argument {arg} (only -y)")
            return 2
    preview = git.run(config.root, "clean", "-ndX")
    if preview.returncode != 0:
        ui.error("pls clean-all: " + (preview.stderr.strip() or "git failed"))
        return preview.returncode
    paths = [
        line.removeprefix("Would remove ").strip()
        for line in preview.stdout.splitlines()
        if line.strip()
    ]
    # We judge our state folder ourselves: whether git lists it (its .gitignore
    # ignores itself) depends on the git: on Linux yes, as a folder or file by
    # file, with git 2.30 on Windows no.
    paths = [p for p in paths if not p.startswith(f"{STATE_DIR}/")]
    # It does not count if it holds only the config cache: every pls run
    # writes that one again, so clean-all would never say "nothing to remove".
    state = os.path.join(config.root, STATE_DIR)
    if _has_state(state):
        paths.append(f"{STATE_DIR}/")
    if not paths:
        ui.note("nothing to remove (no ignored files)")
        return 0
    ui.line(ui.paint(f"This removes {len(paths)} ignored path(s):", YELLOW, BOLD))
    for p in paths:
        ui.line(f"  {p}")
    if not yes:
        if not interactive():
            ui.error("not asking without a terminal; run with -y to remove them")
            return 1
        if not ui.confirm("Remove them?"):
            ui.line("cancelled, nothing removed")
            return 1
    done = git.run(config.root, "clean", "-fdX")
    if done.returncode != 0:
        ui.error("pls clean-all: " + (done.stderr.strip() or "git failed"))
        return done.returncode
    _remove_tree(state)
    ui.line(f"removed {len(paths)} path(s)")
    return 0


# --- Internals ----------------------------------------------------------------


def _install(config: Config, ui: Ui, args: list[str]) -> int:
    from .install import install  # lazy: only needed when installing

    return install(config, ui, args)


def _init(config: Config, ui: Ui, args: list[str]) -> int:
    # Inside a project: here a pls.yml exists already (init refuses), or it
    # is in a parent and init writes a new one for this directory.
    from . import init  # lazy: only needed here

    return init.run(os.getcwd(), ui, args, found=config.path)


def _nice(config: Config, ui: Ui, args: list[str]) -> int:
    from .nice import nice  # lazy: only needed here

    return nice(config, ui, args)


def _push(config: Config, ui: Ui, args: list[str]) -> int:
    from .push import push  # lazy: only needed when pushing

    return push(config, ui, args)


def _ci(config: Config, ui: Ui, args: list[str]) -> int:
    from .ci import ci  # lazy: only needed here

    return ci(config, ui, args)


def _release(config: Config, ui: Ui, args: list[str]) -> int:
    from .release import release  # lazy: only needed when releasing

    return release(config, ui, args)


def _timings_table(ui: Ui, rows: list[tuple[float, list[str]]]) -> None:
    """Look chosen by Dani from three previews (20.12.2026): the median right
    after the name, bright, with a bar like the progress bar, so you see at a
    glance what eats the time; the rest gray; the count of runs near the end.
    A vertical line after the name and a rule under the header separate both
    row and column headers."""
    header = ["task", "median", "min", "max", "runs", "last run"]
    cells = [c for _, c in rows]
    widths = [max(len(row[i]) for row in [header, *cells]) for i in range(len(header))]
    plain = ui.full != "#"  # Unicode works here
    bar_line, cross, rule = ("│", "┼", "─") if plain else ("|", "+", "-")
    longest = rows[0][0]

    def right(column: int, text: str) -> str:
        return text.rjust(widths[column])

    head = (
        f"{'task'.ljust(widths[0])} {bar_line} {right(1, 'median')}  {' ' * TIMINGS_BAR}  "
        f"{right(2, 'min')}  {right(3, 'max')}  {right(4, 'runs')}  last run"
    )
    ui.line(ui.paint(head, DIM))
    gaps = 1 + 5 * 2  # after the vertical line, then two spaces between columns
    after = sum(widths[1:]) + TIMINGS_BAR + gaps
    ui.line(ui.paint(rule * (widths[0] + 1) + cross + rule * after, DIM))
    for median, (task, median_text, low, high, runs, last) in rows:
        filled = max(1, round(TIMINGS_BAR * median / longest))
        bar = ui.paint(ui.full * filled, CYAN) + ui.paint(ui.empty * (TIMINGS_BAR - filled), DIM)
        rest = f"{right(2, low)}  {right(3, high)}  {right(4, runs)}  {last}"
        ui.line(
            f"{task.ljust(widths[0])} {ui.paint(bar_line, DIM)} "
            f"{ui.paint(right(1, median_text), BOLD)}  {bar}  {ui.paint(rest.rstrip(), DIM)}"
        )


def _has_state(state: str) -> bool:
    try:
        return bool(set(os.listdir(state)) - {".gitignore", CONFIG_CACHE})
    except OSError:
        return False


def _remove_tree(path: str) -> None:
    if not os.path.isdir(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)


def _make_writable_and_retry(func: Callable[[str], object], path: str, _exc: object) -> None:
    # Windows refuses to delete read-only files (git objects, some npm files).
    os.chmod(path, stat.S_IWRITE)
    func(path)
