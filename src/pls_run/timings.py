"""How long tasks took before, for the progress bar in the status line.

Kept apart from the task cache (cache.py): there a failure removes the entry,
here we want the history of successful runs. Arguments are part of the key,
because `simulate --map 7` and `simulate --stats 100` take very different
times (variant A, decided with Dani on 20.12.2026).
"""

from __future__ import annotations

from .state import read_json, write_json

TIMINGS_FILE = "timings.json"
KEEP_RUNS = 5  # per key; the median of these is the estimate
KEEP_KEYS = 200  # runs with tokens or file names as arguments are often unique


def key(name: str, args: list[str]) -> str:
    return " ".join([name, *args])


def estimate(root: str, k: str) -> float | None:
    """Expected seconds: the median of the last runs, so that one run under
    load does not throw it off. None if the task never succeeded before."""
    runs = read_json(root, TIMINGS_FILE).get(k)
    if not isinstance(runs, list) or not runs:
        return None
    runs = sorted(runs)
    mid = len(runs) // 2
    return runs[mid] if len(runs) % 2 else (runs[mid - 1] + runs[mid]) / 2


def record(root: str, k: str, seconds: float):
    # Read again and change only our own entry, as the task cache does:
    # another pls may have written meanwhile.
    data = read_json(root, TIMINGS_FILE)
    runs = data.pop(k, None)
    runs = runs if isinstance(runs, list) else []
    data[k] = (runs + [round(seconds, 2)])[-KEEP_RUNS:]  # last, so newest
    for old in list(data)[: max(0, len(data) - KEEP_KEYS)]:
        del data[old]  # dicts keep insertion order: the least recent go first
    try:
        write_json(root, TIMINGS_FILE, data)
    except OSError:
        pass  # only a nicer status line is lost
