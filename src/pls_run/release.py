"""pls release: tag the current commit with the version from CHANGELOG.md and push.

The changelog is prepared by hand and committed beforehand. Its first `##`
section names the next release, e.g. `## 2.1 – Claudy learns to raid`.
`## Unreleased` collects entries while the version is not decided yet.

pls release makes no commits. It checks, runs the `check` task if there is
one, asks, tags, and pushes main, the tag and the release branch in one go.
It is the only built-in task that sends something out, so it always asks
and refuses without a terminal; there is deliberately no -y.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass  # fine here: this module loads only for `pls release`

from .config import BUILTIN, Config
from .ui import BOLD, DIM, GREEN, RED, Ui, interactive

CHANGELOG = "CHANGELOG.md"
MAIN = "main"
RELEASE_BRANCH = "release"
REMOTE = "origin"

_HEADING = re.compile(
    r"^##\s+\[?v?(?P<version>\d+(?:\.\d+)+)\]?\s*(?:[-–—:]\s*(?P<title>.*?))?\s*$"
)


class ReleaseError(Exception):
    pass


@dataclass
class Section:
    version: str
    title: str
    body: str

    @property
    def tag(self) -> str:
        return f"v{self.version}"

    @property
    def heading(self) -> str:
        return f"{self.version} – {self.title}" if self.title else self.version


def parse_changelog(text: str) -> Section:
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith("## ")), None)
    if start is None:
        raise ReleaseError(f"{CHANGELOG}: no '## <version>' section")
    heading = lines[start]
    if heading[3:].strip().lower().strip("[]") == "unreleased":
        raise ReleaseError(
            f"{CHANGELOG}: the top section is Unreleased; give it a version first, "
            f"e.g. '## 2.1 – Title', and commit"
        )
    m = _HEADING.match(heading)
    if not m:
        raise ReleaseError(
            f"{CHANGELOG}: cannot read the version in '{heading}'; expected e.g. '## 2.1 – Title'"
        )
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    body = "\n".join(lines[start + 1 : end]).strip()
    return Section(version=m["version"], title=m["title"] or "", body=body)


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split("."))


def release(config: Config, ui: Ui, args: list[str]) -> int:
    if args:
        ui.line(
            ui.paint(f"pls release: takes no arguments (the version comes from {CHANGELOG})", RED)
        )
        return 2
    try:
        section = _prepare(config, ui)
    except ReleaseError as e:
        ui.line(ui.paint(f"pls release: {e}", RED))
        return 1

    if "check" in config.tasks and config.tasks["check"].origin != BUILTIN:
        from .runner import Runner  # lazy: runner imports builtins indirectly

        code = Runner(config, ui).run("check", [])
        if code != 0:
            ui.line(ui.paint("pls release: check failed, nothing tagged or pushed", RED))
            return code

    question = f"Tag {section.tag} and push {MAIN}, {section.tag} and {RELEASE_BRANCH} to {REMOTE}?"
    if not _confirm(ui, question):
        ui.line("cancelled, nothing tagged or pushed")
        return 1

    message = section.heading + (f"\n\n{section.body}" if section.body else "")
    # Not captured: git may ask for a GPG passphrase or credentials. --quiet
    # drops progress and the list of refs, but errors and questions still show.
    if _git_live(config, "tag", "-a", section.tag, "-m", message) != 0:
        ui.line(ui.paint(f"pls release: could not create tag {section.tag}", RED))
        return 1
    # Not as status line: a question or error of git would land on top of it.
    ui.line(f"pushing {MAIN}, {section.tag} and {RELEASE_BRANCH} to {REMOTE}")
    push = _git_live(
        config,
        "push",
        "--quiet",
        "--atomic",
        REMOTE,
        MAIN,
        section.tag,
        f"{MAIN}:refs/heads/{RELEASE_BRANCH}",
    )
    if push != 0:
        _git(config, "tag", "-d", section.tag)  # so that a second try starts clean
        ui.line(
            ui.paint(
                f"pls release: push failed, nothing changed on {REMOTE} "
                f"(local tag {section.tag} removed again)",
                RED,
            )
        )
        return push
    ui.line(f"pushed {MAIN}, {section.tag} and {RELEASE_BRANCH} to {REMOTE}")
    ui.line(ui.paint(f"released {section.heading}", GREEN, BOLD))
    return 0


def _prepare(config: Config, ui: Ui) -> Section:
    path = os.path.join(config.root, CHANGELOG)
    try:
        with open(path, encoding="utf-8") as f:
            section = parse_changelog(f.read())
    except OSError:
        raise ReleaseError(
            f"no {CHANGELOG}; write one whose first section is e.g. '## 1.0 – Title'"
        ) from None

    last = _git_out(
        config, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", allow_fail=True
    )
    ui.line(
        f"Next release from {CHANGELOG}: {ui.paint(section.heading, BOLD)}"
        + ui.paint(f"   (last tag: {last or 'none'})", DIM)
    )

    checks: list[str] = []

    def passed(text: str) -> None:
        checks.append(f"{text} {ui.ok}")
        ui.status("Checking: " + "  ".join(checks))

    branch = _git_out(config, "rev-parse", "--abbrev-ref", "HEAD")
    if branch != MAIN:
        raise ReleaseError(f"on branch '{branch}', releases are made from '{MAIN}'")
    passed(f"on {MAIN}")
    if _git_out(config, "status", "--porcelain"):
        raise ReleaseError("uncommitted changes; commit or stash them first")
    passed("clean")
    if _git(config, "fetch", "--quiet", REMOTE).returncode != 0:
        raise ReleaseError(f"git fetch {REMOTE} failed")
    head = _git_out(config, "rev-parse", "HEAD")
    remote_main = _git_out(config, "rev-parse", f"{REMOTE}/{MAIN}", allow_fail=True)
    if (
        remote_main
        and _git(config, "merge-base", "--is-ancestor", remote_main, head).returncode != 0
    ):
        raise ReleaseError(f"{REMOTE}/{MAIN} has commits you don't have; pull first")
    passed(f"up to date with {REMOTE}")
    if _git(config, "rev-parse", "-q", "--verify", f"refs/tags/{section.tag}").returncode == 0:
        raise ReleaseError(
            f"tag {section.tag} exists already; add a new version section to {CHANGELOG}"
        )
    passed(f"tag {section.tag} free")
    if last and version_key(section.version) <= version_key(last.lstrip("v")):
        raise ReleaseError(f"version {section.version} is not newer than {last}")
    if last:
        passed(f"{section.version} > {last.lstrip('v')}")
    remote_release = _git_out(config, "rev-parse", f"{REMOTE}/{RELEASE_BRANCH}", allow_fail=True)
    if (
        remote_release
        and _git(config, "merge-base", "--is-ancestor", remote_release, head).returncode != 0
    ):
        raise ReleaseError(
            f"{REMOTE}/{RELEASE_BRANCH} is not an ancestor of {MAIN}; it can only move "
            f"forward, check what happened there"
        )
    passed(f"{RELEASE_BRANCH} can move forward")
    ui.line("Checking: " + "  ".join(checks))
    return section


def _confirm(ui: Ui, question: str) -> bool:
    if not interactive():
        ui.line(ui.paint("pls release only runs from a terminal, where a person can answer", RED))
        return False
    ui.out.write(f"{question} [y/N] ")
    ui.out.flush()
    try:
        return input().strip().lower() in ("y", "yes", "j", "ja")
    except (EOFError, KeyboardInterrupt):
        return False


def _git(config: Config, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=config.root,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _git_out(config: Config, *args: str, allow_fail: bool = False) -> str:
    r = _git(config, *args)
    if r.returncode != 0:
        if allow_fail:
            return ""
        raise ReleaseError(f"git {' '.join(args)} failed: {r.stderr.strip()}")
    return r.stdout.strip()


def _git_live(config: Config, *args: str) -> int:
    return subprocess.run(["git", *args], cwd=config.root, check=False).returncode
