"""Reading and validating pls.yml.

YAML is pleasant to read but has traps (a bare `no` becomes False, ` #` starts
a comment, duplicate keys silently overwrite each other). We therefore check
the file strictly and fail with a clear message instead of guessing.
"""

from __future__ import annotations

import difflib
import os
from collections.abc import Callable, Iterable  # not typing: Python loads this one anyway

from . import __version__, commands
from .state import read_json, stamp, write_json

TYPE_CHECKING = False  # not from typing: slow to import (docs/decisions.md)
if TYPE_CHECKING:
    from yaml import MappingNode, SafeLoader

    from .ui import Ui

# yaml is imported only when a file must really be parsed (see _ParseCache).

FILENAME = "pls.yml"

TOP_KEYS = {"include", "tasks"}
TASK_KEYS = {"desc", "run", "deps", "output", "shell", "sources", "outputs", "report"}
# What a task shows: its output only on failure, everything on the real
# terminal, or everything as it happens with the progress bar below.
ON_ERROR, LIVE, STREAM = "on-error", "live", "stream"
OUTPUT_MODES = (ON_ERROR, LIVE, STREAM)
REPORT_KEYS = {"match", "take", "equals", "tolerance", "min", "max", "optional", "unit"}
TAKES = ("last", "first", "all", "count")
SINGLE_TAKES = ("last", "first")  # these give one value, the others a list or number
DEFAULT_TAKE = "last"

BUILTIN = "built-in"  # origin of built-in tasks

CONFIG_CACHE = "config.json"

# Raise when parsing changes (say, a new constructor in _yaml_loader): an
# editable install keeps its version number, so old entries would survive.
CACHE_FORMAT = 1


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
        # False for built-ins that only show something (`pls timings`): a
        # "✓ succeeded (took 0 ms)" under a table is noise. Failures still say so.
        self.summary = summary


class Config:
    def __init__(self, root: str, path: str, tasks: dict[str, Task]) -> None:
        self.root = root  # directory containing pls.yml; tasks run here
        self.path = path
        self.tasks = tasks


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
    from .builtins import builtin_tasks  # lazy: avoids an import cycle

    # Built-in tasks first, so that included files and pls.yml override them.
    tasks: dict[str, Task] = {t.name: t for t in builtin_tasks()}
    cache = _ParseCache(root)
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


def suggest(word: object, options: Iterable[str]) -> str:
    match = difflib.get_close_matches(str(word), list(options), n=1)
    return f" (did you mean '{match[0]}'?)" if match else ""


# --- Cache of parsed files ----------------------------------------------------


class _ParseCache:
    """Remembers what YAML parsing returned for each file, by size and mtime.

    Importing yaml is about a third of the start time (25 of 70 ms). With an
    unchanged pls.yml we read the parsed data from JSON instead; json is loaded
    anyway. Only parsing is skipped: all checks still run on the data, so
    messages and behavior are the same with and without the cache.

    The cache is written only after the whole config passed all checks. This
    matters: JSON turns every key into text, so a task named `no:` (False in
    YAML) would come back as "false" and slip through the "is not text" check.
    Data that passed the checks holds only text keys, text, lists of text,
    numbers (report bounds), true/false and null, which survive JSON unchanged.
    Errors are never cached.
    """

    def __init__(self, root: str) -> None:
        self.root = root
        data = read_json(root, CONFIG_CACHE)
        valid = data.get("format") == CACHE_FORMAT and data.get("pls") == __version__
        self.files: dict = data.get("files", {}) if valid else {}
        self.used: dict = {}  # what this load read; replaces files when saved
        self.parsed = False

    def read(self, path: str, shown: str) -> object:
        # stat first, then read. If the file changes in between, we store the
        # new content with the old stamp, which costs one more parse next time.
        # The other order would store the old content with the new stamp and
        # keep serving it until the file changes again.
        try:
            file_stamp = stamp(path)
        except OSError:
            file_stamp = None  # _read_yaml reports the error
        entry = self.files.get(path)
        if file_stamp is not None and isinstance(entry, dict) and entry.get("stamp") == file_stamp:
            data = entry.get("data")
        else:
            data = _read_yaml(path, shown)
            self.parsed = True
        if file_stamp is not None:
            self.used[path] = {"stamp": file_stamp, "data": data}
        return data

    def save(self) -> None:
        # Write only after a parse or when a file is no longer included, so an
        # ordinary start does not write at all.
        if not self.parsed and self.used.keys() == self.files.keys():
            return
        state = {"format": CACHE_FORMAT, "pls": __version__, "files": self.used}
        try:
            # No sort_keys: the order of tasks matters (listing, overrides).
            write_json(self.root, CONFIG_CACHE, state)
        except OSError:
            pass  # only a speed-up; a read-only folder must not break pls


# --- YAML loading -------------------------------------------------------------


_loader: type[SafeLoader] | None = None


def _yaml_loader() -> type[SafeLoader]:
    global _loader
    if _loader is None:
        import yaml

        base = getattr(yaml, "CSafeLoader", yaml.SafeLoader)  # the C loader is faster

        class Loader(base):  # type: ignore[misc, valid-type]  # base is known only at run time
            pass

        Loader.add_constructor(
            yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_without_duplicates
        )
        _loader = Loader
    return _loader


def _mapping_without_duplicates(loader: SafeLoader, node: MappingNode, deep: bool = False) -> dict:
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise ConfigError(f"line {key_node.start_mark.line + 1}: duplicate key '{key}'")
        seen.add(key)
    return loader.construct_mapping(node, deep)


def _read_yaml(path: str, shown: str) -> object:
    import yaml

    loader = _yaml_loader()
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.load(f, Loader=loader)  # a safe loader, see _yaml_loader
    except OSError as e:
        raise ConfigError(f"{shown}: cannot read: {e.strerror}") from None
    except ConfigError as e:
        raise ConfigError(f"{shown}: {e}") from None
    except yaml.YAMLError as e:
        raise ConfigError(f"{shown}: invalid YAML: {e}") from None


# --- Validation ---------------------------------------------------------------


def _load_file(
    path: str, root: str, tasks: dict[str, Task], stack: list[str], cache: _ParseCache
) -> None:
    shown = os.path.relpath(path, root).replace(os.sep, "/")
    if path in stack:
        raise ConfigError(f"{shown}: include cycle")
    data = cache.read(path, shown)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"{shown}: expected keys 'include' and 'tasks' at the top")
    _check_keys(data, TOP_KEYS, shown)

    # Included files first, so that our own tasks override theirs.
    for inc in _string_list(data.get("include", []), f"{shown}: include"):
        inc_path = os.path.normpath(os.path.join(os.path.dirname(path), inc))
        _load_file(inc_path, root, tasks, stack + [path], cache)

    raw_tasks = data.get("tasks", {}) or {}
    if not isinstance(raw_tasks, dict):
        raise ConfigError(f"{shown}: 'tasks' must be a mapping of task names")
    for name, raw in raw_tasks.items():
        task = _parse_task(name, raw, shown)
        tasks.pop(task.name, None)  # an override takes the position in this file
        tasks[task.name] = task


def _parse_task(name: object, raw: object, shown: str) -> Task:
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
    task.output = _string(raw.get("output", ON_ERROR), f"{where}: output")
    if task.output not in OUTPUT_MODES:
        raise ConfigError(
            f"{where}: output must be one of {', '.join(OUTPUT_MODES)}, not '{task.output}'"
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
    task.report = _report(raw.get("report", {}), where)
    if task.report:
        if not task.commands:
            raise ConfigError(f"{where}: report needs run (it reads the output)")
        if task.output == LIVE:
            # live hands the command the real terminal, so pls never sees
            # the output (decided with Dani 21.12.2026, docs/design/report.md).
            raise ConfigError(
                f"{where}: report needs to read the output, which output: live "
                f"does not; use output: stream (shows it as it happens too)"
            )
    return task


def _report(value: object, where: str) -> dict[str, dict]:
    """Checks the report entries. The patterns are compiled only when the task
    runs: compiling here would import re (11 ms) on every start."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{where}: report must be a mapping of value names")
    report: dict[str, dict] = {}
    for name, spec in value.items():
        if not isinstance(name, str):
            raise ConfigError(f"{where}: report name {name!r} is not text; put it in quotes")
        at = f"{where}: report '{name}'"
        if not isinstance(spec, dict):
            raise ConfigError(f"{at}: expected {{ match: '...' }}, got {spec!r}")
        _check_keys(spec, REPORT_KEYS, at)
        if "match" not in spec:
            raise ConfigError(f"{at}: needs match (a regular expression)")
        _string(spec["match"], f"{at}: match")
        take = _string(spec.get("take", DEFAULT_TAKE), f"{at}: take")
        if take not in TAKES:
            raise ConfigError(f"{at}: take must be one of {', '.join(TAKES)}, not '{take}'")
        if "equals" in spec and not (isinstance(spec["equals"], str) or _is_number(spec["equals"])):
            raise ConfigError(f"{at}: equals must be text or a number, got {spec['equals']!r}")
        for key in ("tolerance", "min", "max"):
            if key in spec and not _is_number(spec[key]):
                raise ConfigError(f"{at}: {key} must be a number, got {spec[key]!r}")
        if "tolerance" in spec:
            if "equals" not in spec:
                raise ConfigError(f"{at}: tolerance needs equals")
            if spec["tolerance"] < 0:
                raise ConfigError(f"{at}: tolerance must not be negative")
        if "min" in spec and "max" in spec and spec["min"] > spec["max"]:
            raise ConfigError(f"{at}: min is greater than max")
        if not isinstance(spec.get("optional", False), bool):
            raise ConfigError(f"{at}: optional must be true or false")
        if spec.get("optional") and take not in SINGLE_TAKES:
            raise ConfigError(f"{at}: optional has no effect with take: {take} (none found is 0)")
        if "unit" in spec:
            if not isinstance(spec["unit"], str) or not spec["unit"].strip():
                raise ConfigError(f"{at}: unit must be text, got {spec['unit']!r}")
            if take == "all":
                raise ConfigError(f"{at}: unit has no effect with take: all (it shows a list)")
        report[name] = spec
    # ${name} must name a single value of the same report.
    for name, spec in report.items():
        equals = spec.get("equals")
        if not isinstance(equals, str):
            continue
        for ref in _references(equals):
            target = report.get(ref)
            if target is None:
                raise ConfigError(
                    f"{where}: report '{name}': equals: unknown value '${{{ref}}}'"
                    + suggest(ref, report)
                )
            if target.get("take", DEFAULT_TAKE) not in SINGLE_TAKES or ref == name:
                raise ConfigError(
                    f"{where}: report '{name}': equals: '${{{ref}}}' must be another "
                    f"single value (take: first or last)"
                )
    return report


def _references(text: str) -> list[str]:
    """The names in `${name}`, found by hand: re would cost 11 ms at start."""
    refs = []
    i = text.find("${")
    while i >= 0:
        end = text.find("}", i)
        if end < 0:
            break
        refs.append(text[i + 2 : end])
        i = text.find("${", end)
    return refs


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _commands(value: object, where: str) -> list[str]:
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


def _string(value: object, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(
            f"{where}: expected text, got {value!r}; "
            f"put it in single quotes ('...') so YAML keeps it as text"
        )
    return value


def _string_list(value: object, where: str) -> list[str]:
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: expected a list of text, got {value!r}")
    return value


def _check_keys(data: dict, allowed: set[str], where: str) -> None:
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{where}: unknown key '{key}'" + suggest(key, allowed))
