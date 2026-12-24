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

from ..config.model import Task
from ..util.state import read_json, stamp, write_json

CACHE_FILE = "cache.json"


def fingerprint(task: Task, root: str) -> str:
    digest = hashlib.sha256()
    parts: list = [task.commands, task.shell]
    if task.report:
        # A changed report needs a run to show the new values. Only then,
        # so that the fingerprints of all other tasks stay as they were.
        parts.append(task.report)
    digest.update(json.dumps(parts).encode())
    for path in _files(root, task.sources):
        size, mtime = stamp(os.path.join(root, path))
        digest.update(f"{path}\0{size}\0{mtime}\n".encode())
    return digest.hexdigest()


def outputs_exist(task: Task, root: str) -> bool:
    return all(glob.glob(pattern, root_dir=root, recursive=True) for pattern in task.outputs)


class Cache:
    def __init__(self, root: str) -> None:
        self.root = root
        # task -> fingerprint, or {"fp": ..., "report": rows} for a task with
        # a report: an up-to-date task shows the report of its last run.
        self.data: dict = read_json(root, CACHE_FILE)

    def up_to_date(self, task: Task, digest: str) -> bool:
        return self._stored_digest(task.name) == digest and outputs_exist(task, self.root)

    def report(self, task: Task) -> list[dict] | None:
        entry = self.data.get(task.name)
        return entry.get("report") if isinstance(entry, dict) else None

    def remember(self, task: Task, digest: str, report: list[dict] | None = None) -> None:
        self._change(task.name, {"fp": digest, "report": report} if report is not None else digest)

    def forget(self, task: Task) -> None:
        """After a failure: the next run must not be skipped."""
        self._change(task.name, None)

    def _stored_digest(self, name: str) -> str | None:
        entry = self.data.get(name)
        return entry.get("fp") if isinstance(entry, dict) else entry

    def _change(self, name: str, entry: str | dict | None) -> None:
        # Read the file again and change only our own entry. Another pls may
        # have run meanwhile (say `pls dev` and `pls test` at once); writing
        # back what we read at our start could undo its forget() and let a
        # failed task count as up to date. What is left is the moment between
        # reading and writing, about a millisecond instead of a whole run.
        data = read_json(self.root, CACHE_FILE)
        if entry is None:
            if data.pop(name, None) is None:
                self.data.pop(name, None)
                return
        else:
            data[name] = entry
        # Errors are not swallowed here: if forget() could not write, the
        # old entry would survive and a failed task would count as up to date.
        write_json(self.root, CACHE_FILE, data, sort_keys=True)
        self.data = data


def _files(root: str, patterns: list[str]) -> list[str]:
    found = set()
    for pattern in patterns:
        for path in glob.glob(pattern, root_dir=root, recursive=True):
            if os.path.isfile(os.path.join(root, path)):
                found.add(path.replace(os.sep, "/"))
    return sorted(found)
