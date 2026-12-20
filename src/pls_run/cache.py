"""Skipping tasks whose sources have not changed.

A task with `sources` gets a fingerprint: its commands plus path, size and
modification time of every source file. If the fingerprint matches the one
from the last successful run and every `outputs` pattern still matches a file,
the task is up to date. Size and mtime instead of content hashes keep it fast;
`pls -f` forces a run when in doubt.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os

from .config import Task

STATE_DIR = ".pls"
CACHE_FILE = "cache.json"


def state_dir(root: str) -> str:
    path = os.path.join(root, STATE_DIR)
    if not os.path.isdir(path):
        os.makedirs(path, exist_ok=True)
        # Keep our state out of git without touching the project's .gitignore.
        with open(os.path.join(path, ".gitignore"), "w", encoding="utf-8") as f:
            f.write("# created by pls\n*\n")
    return path


def _files(root: str, patterns: list[str]) -> list[str]:
    found = set()
    for pattern in patterns:
        for p in glob.glob(pattern, root_dir=root, recursive=True):
            if os.path.isfile(os.path.join(root, p)):
                found.add(p.replace(os.sep, "/"))
    return sorted(found)


def fingerprint(task: Task, root: str) -> str:
    h = hashlib.sha256()
    h.update(json.dumps([task.commands, task.shell]).encode())
    for p in _files(root, task.sources):
        st = os.stat(os.path.join(root, p))
        h.update(f"{p}\0{st.st_size}\0{st.st_mtime_ns}\n".encode())
    return h.hexdigest()


def outputs_exist(task: Task, root: str) -> bool:
    return all(
        glob.glob(pattern, root_dir=root, recursive=True) for pattern in task.outputs
    )


class Cache:
    def __init__(self, root: str):
        self.root = root
        self.path = os.path.join(root, STATE_DIR, CACHE_FILE)
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data: dict[str, str] = json.load(f)
        except (OSError, ValueError):
            self.data = {}

    def up_to_date(self, task: Task, fp: str) -> bool:
        return self.data.get(task.name) == fp and outputs_exist(task, self.root)

    def remember(self, task: Task, fp: str):
        self.data[task.name] = fp
        self._save()

    def forget(self, task: Task):
        """After a failure: the next run must not be skipped."""
        if self.data.pop(task.name, None) is not None:
            self._save()

    def _save(self):
        state_dir(self.root)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1, sort_keys=True)
        os.replace(tmp, self.path)  # atomic: never a half-written cache
