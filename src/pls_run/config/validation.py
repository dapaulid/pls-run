"""Checks of what pls.yml says about a task.

YAML is pleasant to read but has traps (a bare `no` becomes False, ` #` starts
a comment, duplicate keys silently overwrite each other). We therefore check
the file strictly and fail with a clear message instead of guessing.
"""

from __future__ import annotations

from ..util.suggest import suggest
from . import commands
from .model import ALWAYS, DEFAULT_TAKE, LIVE, ON_ERROR, SINGLE_TAKES, STREAM, ConfigError, Task

TASK_KEYS = {"desc", "run", "deps", "output", "summary", "shell", "sources", "outputs", "report"}
OUTPUT_MODES = (ON_ERROR, LIVE, STREAM)
SUMMARY_MODES = (ALWAYS, ON_ERROR)
REPORT_KEYS = {"match", "take", "equals", "tolerance", "min", "max", "optional", "unit"}
TAKES = ("last", "first", "all", "count")


# --- Public API ---------------------------------------------------------------


def parse_task(name: object, raw: object, shown: str) -> Task:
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
    check_keys(raw, TASK_KEYS, where)
    task = Task(name=name, origin=shown)
    task.desc = _string(raw.get("desc", ""), f"{where}: desc")
    task.commands = _commands(raw.get("run", ""), where)
    task.deps = string_list(raw.get("deps", []), f"{where}: deps")
    task.output = _string(raw.get("output", ON_ERROR), f"{where}: output")
    if task.output not in OUTPUT_MODES:
        raise ConfigError(
            f"{where}: output must be one of {', '.join(OUTPUT_MODES)}, not '{task.output}'"
        )
    summary = _string(raw.get("summary", ALWAYS), f"{where}: summary")
    if summary not in SUMMARY_MODES:
        raise ConfigError(
            f"{where}: summary must be one of {', '.join(SUMMARY_MODES)}, not '{summary}'"
        )
    task.summary = summary == ALWAYS
    shell = raw.get("shell", False)
    if not isinstance(shell, bool):
        raise ConfigError(f"{where}: shell must be true or false")
    task.shell = shell
    task.sources = string_list(raw.get("sources", []), f"{where}: sources")
    task.outputs = string_list(raw.get("outputs", []), f"{where}: outputs")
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


def string_list(value: object, where: str) -> list[str]:
    if isinstance(value, str):
        return [value]
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigError(f"{where}: expected a list of text, got {value!r}")
    return value


def check_keys(data: dict, allowed: set[str], where: str) -> None:
    for key in data:
        if key not in allowed:
            raise ConfigError(f"{where}: unknown key '{key}'" + suggest(key, allowed))


# --- Internals ----------------------------------------------------------------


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
        check_keys(spec, REPORT_KEYS, at)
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
