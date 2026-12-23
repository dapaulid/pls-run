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
import sys
import tomllib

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
    steps, notes, problems = plan(config.root)
    for note in notes:
        ui.line(ui.paint(note, YELLOW))
    if problems:
        for problem in problems:
            ui.line(ui.paint(problem, RED))
        return 1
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
            code = subprocess.run([exe, *argv[1:]], cwd=config.root, check=False).returncode
        except KeyboardInterrupt:
            return INTERRUPTED
        if code != 0:
            return code
    return 0


def plan(root: str) -> tuple[list[list[str]], list[str], list[str]]:
    """The commands to run, notes about what is not installed and why, and
    problems that stop the install before anything runs."""
    steps: list[list[str]] = []
    notes: list[str] = []
    problems: list[str] = []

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
        uv = ["uv", "tool", "install", "--editable", "."]
        try:
            project = _project(pyproject)
        except (OSError, ValueError) as e:  # ValueError: not TOML, or not UTF-8
            problems.append(f"pyproject.toml cannot be read, fix it first: {e}")
            return steps, notes, problems
        if not project.get("scripts"):
            notes.append(
                "pyproject.toml has no [project.scripts], so there is no command to "
                "install; dependencies of a library are not installed (yet)"
            )
        elif _is_running_tool(project.get("name", "")):
            problems.append(
                "pls cannot reinstall itself: uv would replace the folder pls is "
                "running from (on Windows that fails and leaves pls broken). "
                f"Run it yourself: {' '.join(uv)}"
            )
        else:
            steps.append(uv)
    return steps, notes, problems


def _project(path: str) -> dict:
    """The [project] table of pyproject.toml, {} if it has none."""
    with open(path, "rb") as f:
        project = tomllib.load(f).get("project", {})
    return project if isinstance(project, dict) else {}


def _is_running_tool(name: str) -> bool:
    """Is this pls running from the uv tool environment of project `name`?

    uv keeps each tool in a folder named after it (...\\uv\\tools\\pls-run), and
    sys.prefix is that folder. Found 20.12.2026: `pls install` in pls-run
    itself made uv delete the Scripts folder holding the running pls.exe,
    which Windows refuses, and the tool was left half installed. Checked on
    every system, not only Windows, so that pls behaves the same everywhere.
    """
    running = os.path.basename(os.path.normpath(sys.prefix))
    return bool(name) and _normalize(running) == _normalize(name)


def _normalize(name: str) -> str:
    # Python package names: case, "-", "_" and "." do not matter (PEP 503).
    return re.sub(r"[-_.]+", "-", name).lower()
