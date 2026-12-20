"""Built-in tasks, available in every project.

A project overrides one by defining a task of the same name in pls.yml.

Convention: everything a project generates goes into build/. That is why
`clean` needs no list of what to delete.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys

from .config import BUILTIN, CONFIG_CACHE, Config, Task
from .state import STATE_DIR
from .ui import BOLD, DIM, RED, YELLOW, Ui, interactive

BUILD_DIR = "build"


def builtin_tasks() -> list[Task]:
    return [
        Task(name="clean", origin=BUILTIN, action=clean,
             desc=f"delete {BUILD_DIR}/ (where all generated files go)"),
        Task(name="clean-all", origin=BUILTIN, action=clean_all,
             desc="delete everything git ignores, like a fresh checkout (asks first; -y: don't ask)"),
        Task(name="install", origin=BUILTIN, action=_install,
             desc="install dependencies, and the project's command on PATH (editable; -n: only show)"),
        Task(name="release", origin=BUILTIN, action=_release,
             desc="tag the version from CHANGELOG.md, push main, tag and release branch (asks first)"),
    ]


def _install(config: Config, ui: Ui, args: list[str]) -> int:
    from .install import install  # lazy: only needed when installing

    return install(config, ui, args)


def _release(config: Config, ui: Ui, args: list[str]) -> int:
    from .release import release  # lazy: only needed when releasing

    return release(config, ui, args)


def clean(config: Config, ui: Ui, args: list[str]) -> int:
    if args:
        ui.line(ui.paint(f"pls clean: takes no arguments (got {' '.join(args)})", RED))
        return 2
    path = os.path.join(config.root, BUILD_DIR)
    if not os.path.isdir(path):
        ui.line(ui.paint(f"nothing to clean ({BUILD_DIR}/ does not exist)", DIM))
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
            ui.line(ui.paint(f"pls clean-all: unknown argument {arg} (only -y)", RED))
            return 2
    preview = _git(config, "clean", "-ndX")
    if preview.returncode != 0:
        ui.line(ui.paint("pls clean-all: " + (preview.stderr.strip() or "git failed"), RED))
        return preview.returncode
    paths = [
        line.removeprefix("Would remove ").strip()
        for line in preview.stdout.splitlines() if line.strip()
    ]
    # git does not list our state folder (its .gitignore ignores itself).
    # It does not count if it holds only the config cache: every pls run
    # writes that one again, so clean-all would never say "nothing to remove".
    state = os.path.join(config.root, STATE_DIR)
    if _has_state(state) and f"{STATE_DIR}/" not in paths:
        paths.append(f"{STATE_DIR}/")
    if not paths:
        ui.line(ui.paint("nothing to remove (no ignored files)", DIM))
        return 0
    ui.line(ui.paint(f"This removes {len(paths)} ignored path(s):", YELLOW, BOLD))
    for p in paths:
        ui.line(f"  {p}")
    if not yes:
        if not interactive():
            ui.line(ui.paint("not asking without a terminal; run with -y to remove them", RED))
            return 1
        ui.out.write("Remove them? [y/N] ")
        ui.out.flush()
        try:
            answer = input().strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer not in ("y", "yes", "j", "ja"):
            ui.line("cancelled, nothing removed")
            return 1
    done = _git(config, "clean", "-fdX")
    if done.returncode != 0:
        ui.line(ui.paint("pls clean-all: " + (done.stderr.strip() or "git failed"), RED))
        return done.returncode
    _remove_tree(state)
    ui.line(f"removed {len(paths)} path(s)")
    return 0


def _has_state(state: str) -> bool:
    try:
        return bool(set(os.listdir(state)) - {".gitignore", CONFIG_CACHE})
    except OSError:
        return False


def _git(config: Config, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", *args], cwd=config.root, capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "", "git not found")


def _remove_tree(path: str):
    if not os.path.isdir(path):
        return
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    else:
        shutil.rmtree(path, onerror=_make_writable_and_retry)


def _make_writable_and_retry(func, path, _exc):
    # Windows refuses to delete read-only files (git objects, some npm files).
    os.chmod(path, stat.S_IWRITE)
    func(path)
