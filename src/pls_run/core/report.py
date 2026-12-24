"""Report: values pulled out of a task's output, with expectations.

Loaded only when a task has a `report`: it imports `re`, which costs about
11 ms of the start (docs/decisions.md). Design in docs/design/report.md.

A result row is plain data, so that it can be kept in the task cache and shown
again when the task is up to date:

    {"name": "pressure", "value": "1013", "ok": True, "expected": "900…1100"}

`value` is text, None (not found) or, for `take: all`, a list of text; for
`all` and `count`, `count` holds the number of matches. `ok` is None when
there was nothing to judge, `expected` is shown after a missed value. `unit` is
there only if the task sets one; it is for display and never compared.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from ..config.model import DEFAULT_TAKE, SINGLE_TAKES
from ..ui.console import BOLD, DIM, RED, Ui

LIST_LIMIT = 20  # entries of a `take: all` list shown, the rest only counted
RULE_WIDTH = 60

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_LINES = re.compile(r"\r\n|\r|\n")
_REF = re.compile(r"\$\{([^}]*)\}")


class ReportError(Exception):
    """A pattern that is no valid regular expression: a mistake in pls.yml,
    found only when the task runs (compiling at load time would import re
    on every start)."""


# --- Public API ---------------------------------------------------------------


def evaluate(report: dict, text: str, judge_missing: bool, where: str) -> list[dict]:
    """The rows for one task. `judge_missing` is False when the command itself
    failed: it may have stopped before printing a value."""
    # Without colors (stream sets FORCE_COLOR); \r ends a line too, since
    # counters overwrite their line with it.
    lines = _LINES.split(_ANSI.sub("", text))
    found: dict[str, list[str]] = {}
    for name, spec in report.items():
        try:
            pattern = re.compile(spec["match"])
        except re.error as e:
            raise ReportError(f"{where}: report '{name}': match: {e}") from None
        hits = []
        for line in lines:
            match = pattern.search(line)
            if match:
                hits.append(match.group(1) if pattern.groups else match.group(0))
        found[name] = hits

    # Single values first, so that ${name} can refer to any of them.
    values: dict[str, str | None] = {}
    for name, spec in report.items():
        hits = found[name]
        take = spec.get("take", DEFAULT_TAKE)
        if take in SINGLE_TAKES:
            values[name] = (hits[0] if take == "first" else hits[-1]) if hits else None

    rows = []
    for name, spec in report.items():
        take = spec.get("take", DEFAULT_TAKE)
        row: dict = {"name": name, "ok": None, "expected": None}
        if spec.get("optional"):
            row["optional"] = True
        if "unit" in spec:
            row["unit"] = spec["unit"].strip()
        if take not in SINGLE_TAKES:
            hits = found[name]
            row["count"] = len(hits)
            row["value"] = hits if take == "all" else str(len(hits))
            subject: str | None = str(len(hits))
        else:
            subject = row["value"] = values[name]
        _judge(row, spec, subject, values, judge_missing)
        rows.append(row)
    return rows


def failed(rows: list[dict]) -> bool:
    return any(r["ok"] is False for r in rows)


def stored(rows: list[dict]) -> list[dict]:
    """For the task cache: long lists cut, like on screen."""
    out = []
    for r in rows:
        if isinstance(r["value"], list):
            r = dict(r, value=r["value"][:LIST_LIMIT])
        out.append(r)
    return out


def render(
    ui: Ui, title: str, reports: list[tuple[str, list[dict]]], log_of: Callable[[str], str]
) -> list[str]:
    """The block above the last line: rule, "<task> report", rule, the rows,
    rule. The task name in the normal color, so that reading from the top one
    sees at once what the report is about (Dani); "report" dim.
    With several tasks their name is the first column, on its first row only
    (Dani's choice of three previews, 21.12.2026). `log_of(task)` gives the
    log path for "… N more"."""
    rule, dot, dash = _chars(ui)
    several = len(reports) > 1
    task_width = max(len(t) for t, _ in reports) if several else 0
    rows = [r for _, rs in reports for r in rs]
    name_width = max(len(r["name"]) for r in rows)
    value_width = max(len(_shown(r, dash)) for r in rows)

    line = ui.paint(rule * RULE_WIDTH, DIM)
    out = [line, f"{title} {ui.paint('report', DIM)}", line]
    for task, task_rows in reports:
        for i, r in enumerate(task_rows):
            prefix = ""
            if several:
                prefix = (
                    ui.paint(task.ljust(task_width), BOLD) if i == 0 else " " * task_width
                ) + "  "
            text = _shown(r, dash)
            if r["ok"] is False or text == "N/A":
                value = ui.paint(text, RED)
            elif text == dash or r.get("count") == 0:
                value = ui.paint(text, DIM)
            else:
                value = text
            if r["expected"]:
                # "a value" for a missing one: no unit behind that
                expected = r["expected"] if r["value"] is None else _with_unit(r["expected"], r)
                value += (
                    " " * (value_width - len(text)) + "  " + ui.paint(f"(expected {expected})", DIM)
                )
            out.append(f"{prefix}{r['name'].ljust(name_width)}  {value}")
            if isinstance(r["value"], list):
                pad = " " * ((task_width + 2) if several else 0) + "  "
                for entry in r["value"][:LIST_LIMIT]:
                    out.append(f"{pad}{ui.paint(dot, DIM)} {entry}")
                more = r["count"] - min(len(r["value"]), LIST_LIMIT)
                if more > 0:
                    out.append(pad + ui.paint(f"… {more} more, see {log_of(task)}", DIM))
    out.append(line)
    return out


# --- Internals ----------------------------------------------------------------


def _judge(row: dict, spec: dict, value: str | None, values: dict, judge_missing: bool) -> None:
    expects = []  # the whole expectation, shown when any part of it is missed
    ok = True
    if value is None:
        if spec.get("optional") or not judge_missing:
            return
        row["ok"], row["expected"] = False, "a value"
        return
    if "equals" in spec:
        want = _resolve(spec["equals"], values)
        tolerance = spec.get("tolerance", 0)
        expects.append(want if not tolerance else f"{want} ± {_number(tolerance)}")
        found_number, wanted_number = _float(value), _float(want)
        if found_number is not None and wanted_number is not None:
            ok = ok and abs(found_number - wanted_number) <= tolerance
        else:
            ok = ok and value == want
    low, high = spec.get("min"), spec.get("max")
    if low is not None or high is not None:
        if low is not None and high is not None:
            expects.append(f"{_number(low)}…{_number(high)}")
        elif low is not None:
            expects.append(f"at least {_number(low)}")
        else:
            expects.append(f"at most {_number(high)}")
        number = _float(value)
        ok = (
            ok
            and number is not None
            and (low is None or number >= low)
            and (high is None or number <= high)
        )
    if expects:
        row["ok"] = ok
        if not ok:
            row["expected"] = ", ".join(expects)


def _resolve(want: object, values: dict) -> str:
    """`${name}` becomes the value found for name; a value that was not found
    stays visible as `${name}`, so the expectation is missed and says why."""
    if not isinstance(want, str):
        return _number(want)

    def sub(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        return match.group(0) if value is None else value

    return _REF.sub(sub, want)


def _float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def _number(x: object) -> str:
    """900 as 900, 0.5 as 0.5 (YAML gives int or float)."""
    return f"{x:g}" if isinstance(x, float) else str(x)


def _shown(r: dict, dash: str) -> str:
    """The value as text, without colors (for the column width)."""
    if isinstance(r["value"], list):
        return str(r["count"])
    if r["value"] is None:
        # Red N/A: something is not as expected (Dani). A dim dash for a
        # value that may be missing.
        return dash if r.get("optional") else "N/A"
    return _with_unit(r["value"], r)


def _with_unit(text: str, r: dict) -> str:
    """`4.2 s`, but `96%` as in the progress bar."""
    unit = r.get("unit")
    if not unit:
        return text
    return text + unit if unit == "%" else f"{text} {unit}"


def _chars(ui: Ui) -> tuple[str, str, str]:
    try:
        "─·—".encode(ui.out.encoding or "ascii")
        return "─", "·", "—"
    except (UnicodeEncodeError, LookupError):
        return "-", "*", "-"
