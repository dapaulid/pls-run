"""Where pls keeps its state: the .pls/ folder next to pls.yml.

Shared by the task cache (cache.py) and the config cache (parse_cache.py).
"""

from __future__ import annotations

import json
import os

STATE_DIR = ".pls"


def state_dir(root: str) -> str:
    path = os.path.join(root, STATE_DIR)
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        # Keep our state out of git without touching the project's .gitignore.
        with open(os.path.join(path, ".gitignore"), "w", encoding="utf-8") as f:
            f.write("# created by pls\n*\n")
    return path


def stamp(path: str) -> list[int]:
    """Size and modification time: cheap evidence that a file has not changed.

    A list, not a tuple, so that it compares equal after a trip through JSON.
    """
    status = os.stat(path)
    return [status.st_size, status.st_mtime_ns]


def read_json(root: str, name: str) -> dict:
    """The stored state, or {} if it is missing or broken."""
    try:
        with open(os.path.join(root, STATE_DIR, name), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_json(root: str, name: str, data: dict, sort_keys: bool = False) -> None:
    """Write atomically: readers see the old or the new file, never half of one.

    The temporary file carries the process id, so that two pls running at the
    same time (say `pls dev` and `pls test`) do not write into the same one.
    Raises OSError; callers decide whether a failed write matters.
    """
    path = os.path.join(state_dir(root), name)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=sort_keys)
        os.replace(tmp, path)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass  # perhaps never created; the error above is the one that matters
        raise
