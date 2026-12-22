"""pls init: write a first pls.yml for the current directory.

Loaded only when used. It looks only for what is certain (Dani, 20.12.2026:
"B in klein"): npm scripts, Python tests in tests/, and a `check` task,
which `pls release` runs first. Everything else is left to the user; the
comments at the top name the keys.
"""

from __future__ import annotations

import json
import os

from .config import FILENAME, ConfigError, load
from .ui import DIM, GREEN, RED, YELLOW, Ui

HEADER = """\
# Tasks for pls: `pls` lists them, `pls TASK [ARGS...]` runs one.
# Per task: desc, run (one command per line), deps (tasks to run first),
# output (on-error, live or stream), shell, sources and outputs (skip a task
# when nothing changed). `pls release` runs the task `check` first.
tasks:
"""

# npm runs these by itself (on install, publish and the like); as tasks of
# their own they would only confuse. pre*/post* scripts are skipped too.
NPM_LIFECYCLE = {
    "install",
    "preinstall",
    "postinstall",
    "prepare",
    "prepublish",
    "prepublishOnly",
    "prepack",
    "postpack",
    "publish",
    "dependencies",
}


def run(cwd: str, ui: Ui, args: list[str], found: str | None) -> int:
    """found: the pls.yml that covers cwd already (here or in a parent)."""
    if args:
        ui.line(ui.paint("pls init: takes no arguments", RED))
        return 2
    path = os.path.join(cwd, FILENAME)
    if os.path.exists(path):
        ui.line(ui.paint(f"pls init: {FILENAME} exists already, nothing changed", RED))
        return 1
    if found:
        # Probably wanted (why else type pls init here), but worth a word:
        # from now on this directory no longer uses the one above.
        rel = os.path.relpath(found, cwd).replace(os.sep, "/")
        ui.line(
            ui.paint(
                f"note: {rel} covered this directory so far; the new one takes over here", YELLOW
            )
        )

    tasks = detect(cwd)
    text = HEADER + "".join(_task_text(t) for t in tasks)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    try:
        load(path)  # what we write must load; a failure here is a bug in pls
    except ConfigError as e:
        os.remove(path)
        ui.line(ui.paint(f"pls init: bug, the new {FILENAME} does not load ({e}); removed it", RED))
        return 1
    names = ", ".join(t["name"] for t in tasks)
    ui.line(ui.paint(f"created {FILENAME}", GREEN) + f" with tasks: {names}")
    print(ui.paint(text.rstrip("\n"), DIM))  # so it can be checked right away
    return 0


def detect(root: str) -> list[dict]:
    tasks: list[dict] = []
    taken: set[str] = set()

    def add(name: str, **keys: object) -> None:
        if name not in taken:
            taken.add(name)
            tasks.append({"name": name, **keys})

    for name, command in _npm_scripts(root):
        add(name=name, desc=_short(command), run=f"npm run {name}")
    if _has_python_tests(root):
        add(name="test", desc="all tests", run="python -m unittest discover -s tests")
    if "test" in taken:
        add(name="check", desc="everything that must pass before a release", deps=["test"])
    if not tasks:
        # live: by default pls shows output only on failure, and an example
        # that prints nothing visible confuses (Dani, 20.12.2026). shell: on
        # Windows echo is part of cmd.exe, not a program of its own.
        add(
            name="hello",
            desc="an example: replace it with your own tasks",
            run="echo hello from pls",
            output="live",
            shell=True,
        )
    return tasks


def _npm_scripts(root: str) -> list[tuple[str, str]]:
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as f:
            scripts = json.load(f).get("scripts") or {}
    except (OSError, ValueError, AttributeError):
        return []  # no package.json, or one we cannot read: nothing to offer
    out = []
    for name, command in scripts.items():
        if not isinstance(command, str) or name in NPM_LIFECYCLE:
            continue
        if any(name.startswith(p) and name[len(p) :] in scripts for p in ("pre", "post")):
            continue  # npm runs pretest/posttest around test by itself
        out.append((name, command))
    return out


def _has_python_tests(root: str) -> bool:
    try:
        return any(
            n.startswith("test_") and n.endswith(".py")
            for n in os.listdir(os.path.join(root, "tests"))
        )
    except OSError:
        return False


def _short(text: str, width: int = 60) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


def _quote(text: str) -> str:
    """YAML single quotes: nothing is special inside except ' itself."""
    return "'" + text.replace("'", "''") + "'"


def _task_text(task: dict) -> str:
    name = task["name"]
    plain = name and all(c.isalnum() or c in "-_" for c in name)
    lines = [f"\n  {name if plain else _quote(name)}:", f"    desc: {_quote(task['desc'])}"]
    if "run" in task:
        lines.append(f"    run: {_quote(task['run'])}")
    if "output" in task:
        lines.append(f"    output: {task['output']}")
    if task.get("shell"):
        lines.append("    shell: true")
    if "deps" in task:
        lines.append(f"    deps: [{', '.join(task['deps'])}]")
    return "\n".join(lines) + "\n"
