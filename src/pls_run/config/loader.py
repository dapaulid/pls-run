"""Finding and loading pls.yml with its includes."""

from __future__ import annotations

import os

from ..util.suggest import suggest
from .model import FILENAME, Config, ConfigError, Task
from .parse_cache import ParseCache
from .validation import check_keys, parse_task, string_list

TOP_KEYS = {"include", "tasks"}


# --- Public API ---------------------------------------------------------------


def find(start: str) -> str | None:
    """Look for pls.yml in start and its parent directories (like git)."""
    here = os.path.abspath(start)
    while True:
        candidate = os.path.join(here, FILENAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


def load(path: str) -> Config:
    root = os.path.dirname(os.path.abspath(path))
    from ..builtins.tasks import builtin_tasks  # lazy: avoids an import cycle

    # Built-in tasks first, so that included files and pls.yml override them.
    tasks: dict[str, Task] = {t.name: t for t in builtin_tasks()}
    cache = ParseCache(root)
    _load_file(os.path.abspath(path), root, tasks, stack=[], cache=cache)
    for task in tasks.values():
        for dep in task.deps:
            if dep not in tasks:
                raise ConfigError(
                    f"{task.origin}: task '{task.name}': unknown dependency '{dep}'"
                    + suggest(dep, tasks)
                )
    cache.save()  # only now: everything stored has passed all checks
    return Config(root=root, path=os.path.abspath(path), tasks=tasks)


# --- Internals ----------------------------------------------------------------


def _load_file(
    path: str, root: str, tasks: dict[str, Task], stack: list[str], cache: ParseCache
) -> None:
    shown = os.path.relpath(path, root).replace(os.sep, "/")
    if path in stack:
        raise ConfigError(f"{shown}: include cycle")
    data = cache.read(path, shown)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{shown}: expected keys 'include' and 'tasks' at the top")
    check_keys(data, TOP_KEYS, shown)

    # Included files first, so that our own tasks override theirs.
    for inc in string_list(data.get("include", []), f"{shown}: include"):
        inc_path = os.path.normpath(os.path.join(os.path.dirname(path), inc))
        _load_file(inc_path, root, tasks, stack + [path], cache)

    raw_tasks = data.get("tasks", {}) or {}
    if not isinstance(raw_tasks, dict):
        raise ConfigError(f"{shown}: 'tasks' must be a mapping of task names")
    for name, raw in raw_tasks.items():
        task = parse_task(name, raw, shown)
        tasks.pop(task.name, None)  # an override takes the position in this file
        tasks[task.name] = task
