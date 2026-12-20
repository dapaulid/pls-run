"""Reading and validating pls.yml.

YAML is pleasant to read but has traps (a bare `no` becomes False, ` #` starts
a comment, duplicate keys silently overwrite each other). We therefore check
the file strictly and fail with a clear message instead of guessing.
"""

from __future__ import annotations

import difflib
import os
from dataclasses import dataclass, field
from typing import Callable

import yaml

from . import commands

FILENAME = "pls.yml"

TOP_KEYS = {"include", "tasks"}
TASK_KEYS = {"desc", "run", "deps", "output", "shell", "sources", "outputs"}
OUTPUT_MODES = ("on-error", "live")


class ConfigError(Exception):
    pass


@dataclass
class Task:
    name: str
    origin: str  # file the task was defined in, relative to the project root
    desc: str = ""
    commands: list[str] = field(default_factory=list)
    deps: list[str] = field(default_factory=list)
    output: str = "on-error"
    shell: bool = False
    sources: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    # Built-in tasks run Python code instead of commands:
    # action(config, ui, args) -> exit code.
    action: Callable | None = None


BUILTIN = "built-in"  # origin of built-in tasks


@dataclass
class Config:
    root: str  # directory containing pls.yml; tasks run here
    path: str
    tasks: dict[str, Task]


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
    from .builtins import builtin_tasks  # lazy: avoids an import cycle

    # Built-in tasks first, so that included files and pls.yml override them.
    tasks: dict[str, Task] = {t.name: t for t in builtin_tasks()}
    _load_file(os.path.abspath(path), root, tasks, stack=[])
    for task in tasks.values():
        for dep in task.deps:
            if dep not in tasks:
                raise ConfigError(
                    f"{task.origin}: task '{task.name}': unknown dependency '{dep}'"
                    + suggest(dep, tasks)
                )
    return Config(root=root, path=os.path.abspath(path), tasks=tasks)


# --- YAML loading -----------------------------------------------------------

_Base = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # the C loader is faster


class _Loader(_Base):  # type: ignore[misc, valid-type]
    pass


def _mapping_without_duplicates(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ConfigError(
                f"line {key_node.start_mark.line + 1}: duplicate key '{key}'"
            )
        seen.add(key)
    return loader.construct_mapping(node, deep)


_Loader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_without_duplicates
)


def _read_yaml(path: str, shown: str):
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.load(f, Loader=_Loader)  # noqa: S506 (safe loader)
    except OSError as e:
        raise ConfigError(f"{shown}: cannot read: {e.strerror}") from None
    except ConfigError as e:
        raise ConfigError(f"{shown}: {e}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{shown}: invalid YAML: {e}") from None


def _load_file(path: str, root: str, tasks: dict[str, Task], stack: list[str]):
    shown = os.path.relpath(path, root).replace(os.sep, "/")
    if path in stack:
        raise ConfigError(f"{shown}: include cycle")
    data = _read_yaml(path, shown)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{shown}: expected keys 'include' and 'tasks' at the top")
    _check_keys(data, TOP_KEYS, shown)

    # Included files first, so that our own tasks override theirs.
    for inc in _string_list(data.get("include", []), f"{shown}: include"):
        inc_path = os.path.normpath(os.path.join(os.path.dirname(path), inc))
        _load_file(inc_path, root, tasks, stack + [path])

    raw_tasks = data.get("tasks", {}) or {}
    if not isinstance(raw_tasks, dict):
        raise ConfigError(f"{shown}: 'tasks' must be a mapping of task names")
    for name, raw in raw_tasks.items():
        task = _parse_task(name, raw, shown)
        tasks.pop(task.name, None)  # an override takes the position in this file
        tasks[task.name] = task


def _parse_task(name, raw, shown: str) -> Task:
    if not isinstance(name, str):
        raise ConfigError(
            f"{shown}: task name {name!r} is not text; YAML reads some words "
            f"(yes, no, on, off) and numbers specially, put the name in quotes"
        )
    where = f"{shown}: task '{name}'"
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: expected keys like desc, run, deps")
    _check_keys(raw, TASK_KEYS, where)
    task = Task(name=name, origin=shown)
    task.desc = _string(raw.get("desc", ""), f"{where}: desc")
    task.commands = _commands(raw.get("run", ""), where)
    task.deps = _string_list(raw.get("deps", []), f"{where}: deps")
    task.output = _string(raw.get("output", "on-error"), f"{where}: output")
    if task.output not in OUTPUT_MODES:
        raise ConfigError(
            f"{where}: output must be one of {', '.join(OUTPUT_MODES)}, "
            f"not '{task.output}'"
        )
    shell = raw.get("shell", False)
    if not isinstance(shell, bool):
        raise ConfigError(f"{where}: shell must be true or false")
    task.shell = shell
    task.sources = _string_list(raw.get("sources", []), f"{where}: sources")
    task.outputs = _string_list(raw.get("outputs", []), f"{where}: outputs")
    if task.outputs and not task.sources:
        raise ConfigError(f"{where}: outputs needs sources (to know when to rebuild)")
    if not task.commands and not task.deps:
        raise ConfigError(f"{where}: needs run or deps")
    return task


def _commands(value, where: str) -> list[str]:
    """One command per line; empty lines and lines starting with # are skipped."""
    text = _string(value, f"{where}: run")
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            commands.split(line)  # fail early on unclosed quotes
        except commands.SplitError as e:
            raise ConfigError(f"{where}: run: {e}") from None
        lines.append(line)
    return lines


def _string(value, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(
            f"{where}: expected text, got {value!r}; "
            f"put it in single quotes ('...') so YAML keeps it as text"
        )
    return value


def _string_list(value, where: str) -> list[str]:
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: expected a list of text, got {value!r}")
    return value


def _check_keys(data: dict, allowed: set[str], where: str):
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{where}: unknown key '{key}'" + suggest(key, allowed))


def suggest(word, options) -> str:
    match = difflib.get_close_matches(str(word), list(options), n=1)
    return f" (did you mean '{match[0]}'?)" if match else ""
