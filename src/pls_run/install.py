"""pls install: dependencies, and the project's own command on PATH.

After `pls install` everything a project needs is there. If the project
offers a command line tool, that command works in every console and always
runs the current code (an editable install), so it can be tried anywhere.
Detected from files every project has anyway:

    package.json     npm install, then npm link if it has "bin"
    pyproject.toml   uv tool install --editable . if it has [project.scripts]

Loaded only when used (like release.py). Design and what was checked:
docs/decisions.md, "install".
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from .config import Config
from .ui import BOLD, DIM, RED, YELLOW, Ui

INTERRUPTED = 130

# Where to get a missing program; shown instead of a bare "not found".
HINTS = {
    "npm": "install Node.js, https://nodejs.org",
    "uv": "install uv, https://docs.astral.sh/uv/",
}


def install(config: Config, ui: Ui, args: list[str]) -> int:
    dry = False
    for arg in args:
        if arg in ("-n", "--dry-run"):
            dry = True
        else:
            ui.line(ui.paint(f"pls install: unknown argument {arg} (only -n)", RED))
            return 2
    steps, notes = plan(config.root)
    for note in notes:
        ui.line(ui.paint(note, YELLOW))
    if not steps and not notes:
        ui.line(ui.paint("nothing to install (no package.json or pyproject.toml)", DIM))
    for argv in steps:
        ui.line(ui.paint("$ " + " ".join(argv), BOLD))
        if dry:
            continue
        exe = shutil.which(argv[0])  # finds npm.cmd on Windows
        if exe is None:
            ui.line(ui.paint(f"pls install: {argv[0]} not found; {HINTS[argv[0]]}", RED))
            return 127
        try:
            # Live, with the console's stdin: installs take a while and may ask.
            code = subprocess.run([exe, *argv[1:]], cwd=config.root).returncode
        except KeyboardInterrupt:
            return INTERRUPTED
        if code != 0:
            return code
    return 0


def plan(root: str) -> tuple[list[list[str]], list[str]]:
    """The commands to run, and notes about what is not installed and why."""
    steps: list[list[str]] = []
    notes: list[str] = []

    package_json = os.path.join(root, "package.json")
    if os.path.isfile(package_json):
        steps.append(["npm", "install"])
        try:
            with open(package_json, encoding="utf-8") as f:
                has_bin = bool(json.load(f).get("bin"))
        except (OSError, ValueError, AttributeError):
            has_bin = False  # npm install reports a broken package.json itself
        if has_bin:
            steps.append(["npm", "link"])

    pyproject = os.path.join(root, "pyproject.toml")
    if os.path.isfile(pyproject):
        if _has_scripts(pyproject):
            steps.append(["uv", "tool", "install", "--editable", "."])
        else:
            notes.append(
                "pyproject.toml has no [project.scripts], so there is no command to "
                "install; dependencies of a library are not installed (yet)"
            )
    return steps, notes


def _has_scripts(path: str) -> bool:
    with open(path, "rb") as f:
        data = f.read()
    try:
        import tomllib  # Python 3.11+
    except ImportError:
        # Python 3.10: good enough for the usual way of writing it.
        return re.search(rb"^\s*\[project\.scripts\]", data, re.MULTILINE) is not None
    try:
        project = tomllib.loads(data.decode("utf-8")).get("project", {})
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return False
    return bool(project.get("scripts"))
