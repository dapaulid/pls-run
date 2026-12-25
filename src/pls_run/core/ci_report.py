"""Reports in GitHub Actions: attached to the job there, read by `pls ci`.

pls prints the values of a report as annotations (`::notice ...`). GitHub shows
them on the page of the run and, unlike the log, gives them out without a login.
One annotation per task and level, with a line `name: value` per value: GitHub
keeps only 10 per step and level, and a person can read them there, too.

Loaded only in GitHub Actions and by `pls ci`.
"""

from __future__ import annotations

import os
import re

from ..ui.console import BOLD, DIM, RED, Ui
from .report import RULE_WIDTH, chars, shown

TITLE = "pls report "  # followed by the name of the task
NOTICE, ERROR = "notice", "error"  # what we write
FAILURE = "failure"  # what GitHub calls an error when we read it

_MATRIX_JOB = re.compile(r"(?P<job>.*) \((?P<values>.*)\)")


class Value:
    def __init__(self, task: str, name: str, text: str, missed: bool) -> None:
        self.task = task
        self.name = name
        self.text = text
        self.missed = missed  # not as expected


# --- Public API ---------------------------------------------------------------


def in_github_actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def annotations(reports: list[tuple[str, list[dict]]]) -> list[str]:
    """The lines that make GitHub attach the reports to the job."""
    out = []
    for task, rows in reports:
        for level, missed in ((NOTICE, False), (ERROR, True)):
            lines = [_line(row) for row in rows if (row["ok"] is False) == missed]
            if lines:
                title = _escape(TITLE + task).replace(":", "%3A").replace(",", "%2C")
                out.append(f"::{level} title={title}::{_escape(chr(10).join(lines))}")
    return out


def parse(annotations: list[dict]) -> list[Value]:
    """Our values among the annotations of a job, as GitHub returns them."""
    values = []
    for annotation in annotations:
        title = annotation.get("title") or ""
        if not title.startswith(TITLE):
            continue
        missed = annotation.get("annotation_level") == FAILURE
        for line in (annotation.get("message") or "").splitlines():
            name, colon, text = line.partition(": ")
            if colon:
                values.append(Value(title.removeprefix(TITLE), name, text, missed))
    return values


def table(ui: Ui, jobs: list[tuple[str, list[Value]]]) -> list[str]:
    """One row per value, one column per job that has any (chosen by Dani,
    25.12.2026): so the systems are easy to compare."""
    jobs = [(job, values) for job, values in jobs if values]
    if not jobs:
        return []
    tasks_of: dict[str, set[str]] = {}
    for _, values in jobs:
        for value in values:
            tasks_of.setdefault(value.name, set()).add(value.task)
    rows: dict[str, dict[int, Value]] = {}
    for column, (_, values) in enumerate(jobs):
        for value in values:
            # The task only where two tasks use the same name.
            clash = len(tasks_of[value.name]) > 1
            label = f"{value.task}: {value.name}" if clash else value.name
            rows.setdefault(label, {})[column] = value

    rule, _, dash = chars(ui)
    header = ["report", *_short_names([job for job, _ in jobs])]
    cells = [
        [label, *(row[i].text if i in row else dash for i in range(len(jobs)))]
        for label, row in rows.items()
    ]
    widths = [max(len(line[i]) for line in [header, *cells]) for i in range(len(header))]
    line = ui.paint(rule * max(RULE_WIDTH, sum(widths) + 2 * (len(widths) - 1)), DIM)
    out = [line, _join(ui, header, widths, [BOLD, *[DIM] * len(jobs)]), line]
    for texts, row in zip(cells, rows.values(), strict=True):
        looks = [_look(row.get(i)) for i in range(len(jobs))]
        out.append(_join(ui, texts, widths, ["", *looks]))
    out.append(line)
    return out


# --- Internals ----------------------------------------------------------------


def _line(row: dict) -> str:
    text = shown(row, "-")
    if row["expected"]:
        text += f" (expected {row['expected']})"
    return f"{row['name']}: {text}"


def _escape(text: str) -> str:
    """GitHub's rules for the text of a workflow command."""
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _short_names(jobs: list[str]) -> list[str]:
    """`check (ubuntu, 3.15)` -> `ubuntu, 3.15`, if all are of the same job."""
    matches = [_MATRIX_JOB.fullmatch(job) for job in jobs]
    if len({m["job"] if m else None for m in matches}) != 1:
        return jobs
    return [m["values"] if m else job for m, job in zip(matches, jobs, strict=True)]


def _look(value: Value | None) -> str:
    if value is None:
        return DIM
    return RED if value.missed else ""


def _join(ui: Ui, texts: list[str], widths: list[int], looks: list[str]) -> str:
    cells = []
    for i, (text, width, look) in enumerate(zip(texts, widths, looks, strict=True)):
        padding = "" if i == len(texts) - 1 else " " * (width - len(text))
        cells.append((ui.paint(text, look) if look else text) + padding)
    return "  ".join(cells)
