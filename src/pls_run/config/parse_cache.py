"""Cache of the parsed files (.pls/config.json), so that most starts skip yaml."""

from __future__ import annotations

from .. import __version__
from ..util.state import read_json, stamp, write_json

CONFIG_CACHE = "config.json"

# Raise when parsing changes (say, a new constructor in yaml_reader.py): an
# editable install keeps its version number, so old entries would survive.
CACHE_FORMAT = 1


class ParseCache:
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
            file_stamp = None  # read_yaml reports the error
        entry = self.files.get(path)
        if file_stamp is not None and isinstance(entry, dict) and entry.get("stamp") == file_stamp:
            data = entry.get("data")
        else:
            from .yaml_reader import read_yaml  # lazy: imports yaml

            data = read_yaml(path, shown)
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
