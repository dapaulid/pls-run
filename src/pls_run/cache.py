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
from .state import read_json, stamp, write_json

CACHE_FILE = "cache.json"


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
        size, mtime = stamp(os.path.join(root, p))
        h.update(f"{p}\0{size}\0{mtime}\n".encode())
    return h.hexdigest()


def outputs_exist(task: Task, root: str) -> bool:
    return all(
        glob.glob(pattern, root_dir=root, recursive=True) for pattern in task.outputs
    )


class Cache:
    def __init__(self, root: str):
        self.root = root
        self.data: dict[str, str] = read_json(root, CACHE_FILE)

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
        # Errors are not swallowed here: if forget() could not write, the
        # old entry would survive and a failed task would count as up to date.
        write_json(self.root, CACHE_FILE, self.data, sort_keys=True)
