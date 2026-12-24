"""How long tasks took before: for the progress bar in the status line and
for `pls timings`.

Kept apart from the task cache (cache.py): there a failure removes the entry,
here we want the history of successful runs. Arguments are part of the key,
because `simulate --map 7` and `simulate --stats 100` take very different
times (variant A, decided with Dani on 20.12.2026).

The file maps each key to {"runs": [seconds, ...], "last": "YYYY-MM-DD HH:MM"}.
"""

from __future__ import annotations

import time

from ..util.state import read_json, write_json

TIMINGS_FILE = "timings.json"
KEEP_RUNS = 20  # per key, for the statistics in `pls timings`
ESTIMATE_RUNS = 5  # the bar uses only the latest, so that it follows changes
TABLE_MIN_S = 1.0  # faster tasks are left out of `pls timings`
KEEP_KEYS = 200  # runs with tokens or file names as arguments are often unique


def key(name: str, args: list[str]) -> str:
    return " ".join([name, *args])


def median(values: list[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def estimate(root: str, task_key: str) -> float | None:
    """Expected seconds: the median of the latest runs, so that one run under
    load does not throw it off. None if the task never succeeded before."""
    runs = _runs(read_json(root, TIMINGS_FILE).get(task_key))[-ESTIMATE_RUNS:]
    return median(runs) if runs else None


def record(root: str, task_key: str, seconds: float) -> None:
    # Read again and change only our own entry, as the task cache does:
    # another pls may have written meanwhile.
    data = read_json(root, TIMINGS_FILE)
    runs = _runs(data.pop(task_key, None))
    data[task_key] = {  # inserted last, so the dict order is least recent first
        "runs": (runs + [round(seconds, 2)])[-KEEP_RUNS:],
        "last": time.strftime("%Y-%m-%d %H:%M"),
    }
    for old in list(data)[: max(0, len(data) - KEEP_KEYS)]:
        del data[old]
    try:
        write_json(root, TIMINGS_FILE, data)
    except OSError:
        pass  # only a nicer status line is lost


def reset(root: str, prefix: str = "") -> list[str]:
    """Forget the runs of all keys starting with `prefix`; returns those keys.
    Useful after making a task faster: the bar follows within 3 runs anyway,
    but the 20 runs behind `pls timings` would mix old and new times.
    Raises OSError: unlike after a run, here the user asked for the write."""
    data = read_json(root, TIMINGS_FILE)
    gone = [task_key for task_key in data if task_key.startswith(prefix)]
    if gone:
        for task_key in gone:
            del data[task_key]
        write_json(root, TIMINGS_FILE, data)
    return gone


def table(
    root: str, prefix: str = "", min_seconds: float = TABLE_MIN_S
) -> tuple[list[tuple[float, list[str]]], int]:
    """Rows for `pls timings` as (median, cells), slowest first, and how many were left
    out for being faster than `min_seconds`. Median and min/max rather than
    mean ± standard deviation: run times scatter upwards only (load), and one
    run at 50 s among 13 s ones turns the mean into a time no run took."""
    from ..ui.text import duration

    rows, hidden = [], 0
    for task_key, entry in read_json(root, TIMINGS_FILE).items():
        runs = _runs(entry)
        if not runs or not task_key.startswith(prefix):
            continue
        typical = median(runs)
        if typical < min_seconds:
            hidden += 1
            continue
        last = entry.get("last", "") if isinstance(entry, dict) else ""
        rows.append(
            (
                typical,
                [
                    task_key,
                    duration(typical),
                    duration(min(runs)),
                    duration(max(runs)),
                    str(len(runs)),
                    last,
                ],
            )
        )
    rows.sort(key=lambda r: -r[0])
    return rows, hidden


def _runs(entry: object) -> list[float]:
    if isinstance(entry, dict):
        entry = entry.get("runs")
    if isinstance(entry, list):  # also the first format of 20.12.2026: a bare list
        return [r for r in entry if isinstance(r, (int, float))]
    return []
