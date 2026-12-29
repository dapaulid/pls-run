"""pls ci: wait for the GitHub Actions runs of the current commit and show them.

Asks GitHub's public API without logging in, so it needs no token and no other
tool, but works only for public repositories, and not for logs. Why not `gh`:
docs/decisions.md. `pls push` waits the same way, `pls release` asks is_green()
before it tags.
"""

from __future__ import annotations

import glob
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass  # fine here: this module loads only when used
from datetime import datetime
from typing import cast

from ..config.model import Config
from ..core import ci_report
from ..ui.console import DIM, GREEN, RED, Ui
from ..ui.text import duration
from ..util import git

API = "https://api.github.com"
REQUEST_TIMEOUT_S = 15
# GitHub allows 60 requests per hour without login. We need one per poll and at
# the end one per run and job, so this is enough to wait for more than 10 minutes.
POLL_S = 15
# After a push it takes some seconds until GitHub lists the runs.
APPEAR_POLL_S = 5
APPEAR_TIMEOUT_S = 30
TICK_S = 0.1  # redraw of the status line

COMPLETED = "completed"
PASSED = ("success", "skipped", "neutral")  # what GitHub itself shows as not failed

_GITHUB_URL = re.compile(r"github\.com[:/](?P<repo>[\w.-]+/[\w.-]+?)(?:\.git)?/?$")


class CiError(Exception):
    """The CI is not green, or there is nothing to look at."""


class CiUnknownError(CiError):
    """We could not find out, say without network."""


@dataclass
class Commit:
    repo: str  # owner/name on GitHub
    sha: str


@dataclass
class Run:
    id: int
    name: str
    status: str
    conclusion: str | None

    @property
    def done(self) -> bool:
        return self.status == COMPLETED

    @property
    def passed(self) -> bool:
        return self.conclusion in PASSED


@dataclass
class Job:
    id: int
    name: str
    conclusion: str | None
    seconds: float
    failed_step: str
    url: str

    @property
    def passed(self) -> bool:
        return self.conclusion in PASSED


# --- Public API ---------------------------------------------------------------


def ci(config: Config, ui: Ui, args: list[str]) -> int:
    if args:
        ui.error(f"pls ci: takes no arguments (got {' '.join(args)})")
        return 2
    try:
        passed = wait_and_show(config.root, ui)
        if passed is None:
            raise CiError("no GitHub workflows here (.github/workflows/, remote origin on GitHub)")
    except CiError as e:
        ui.error(f"pls ci: {e}")
        return 1
    return 0 if passed else 1


def wait_and_show(root: str, ui: Ui) -> bool | None:
    """Waits for all runs of the current commit and lists their jobs. Have they
    passed? None if the project has no CI on GitHub."""
    commit = _find_commit(root)
    if commit is None:
        return None
    runs = _wait(ui, commit)
    jobs = [(run, job) for run in runs for job in _fetch_jobs(commit, run)]
    names = [f"{run.name}: {job.name}" if len(runs) > 1 else job.name for run, job in jobs]
    _show_jobs(ui, names, [job for _, job in jobs])
    _show_reports(ui, commit, names, [job for _, job in jobs])
    return all(run.passed for run in runs)


def is_green(root: str) -> bool:
    """True if all runs of the current commit have passed, False if the project
    has no CI on GitHub. Does not wait: raises CiError if they failed or are
    still running, CiUnknownError if we cannot tell."""
    commit = _find_commit(root)
    if commit is None:
        return False
    runs = _fetch_runs(commit)
    if not runs:
        raise CiUnknownError(f"GitHub has no run for commit {commit.sha[:7]}")
    failed = [run.name for run in runs if run.done and not run.passed]
    if failed:
        raise CiError(f"CI failed ({', '.join(failed)}); see pls ci")
    running = [run.name for run in runs if not run.done]
    if running:
        raise CiError(f"CI is still running ({', '.join(running)}); wait for it with pls ci")
    return True


# --- Internals ----------------------------------------------------------------


def _find_commit(root: str) -> Commit | None:
    """The current commit on GitHub, None if the project has no CI there."""
    top = git.run(root, "rev-parse", "--show-toplevel")
    if top.returncode != 0:
        raise CiError(top.stderr.strip())
    workflows = os.path.join(top.stdout.strip(), ".github", "workflows")
    if not glob.glob("*.y*ml", root_dir=workflows):
        return None
    match = _GITHUB_URL.search(git.run(root, "remote", "get-url", "origin").stdout.strip())
    if match is None:
        return None
    sha = git.run(root, "rev-parse", "HEAD").stdout.strip()
    # Git knows this without asking: it notes what it pushed and fetched.
    if not git.run(root, "branch", "--remotes", "--contains", "HEAD").stdout.strip():
        raise CiError(f"commit {sha[:7]} is not on GitHub yet; git push first")
    return Commit(repo=match["repo"], sha=sha)


def _wait(ui: Ui, commit: Commit) -> list[Run]:
    start = time.monotonic()
    while True:
        runs = _fetch_runs(commit)
        waited_s = time.monotonic() - start
        if runs and all(run.done for run in runs):
            return runs
        if not runs and waited_s > APPEAR_TIMEOUT_S:
            raise CiUnknownError(f"GitHub has no run for commit {commit.sha[:7]}")
        text = ", ".join(f"{run.name}: {run.status.replace('_', ' ')}" for run in runs)
        poll_s = POLL_S if runs else APPEAR_POLL_S
        _sleep(ui, start, poll_s, text or "waiting for GitHub to start")


def _sleep(ui: Ui, start: float, seconds: float, text: str) -> None:
    end = time.monotonic() + seconds
    while (now := time.monotonic()) < end:
        ui.status(f"… ci  {ui.progress(now - start, None)}  {ui.paint(text, DIM)}")
        time.sleep(TICK_S)


def _show_jobs(ui: Ui, names: list[str], jobs: list[Job]) -> None:
    width = max((len(name) for name in names), default=0)
    for name, job in zip(names, jobs, strict=True):
        mark = ui.paint(ui.ok, GREEN) if job.passed else ui.paint(ui.fail, RED)
        line = f"  {mark} {name.ljust(width)}  {ui.paint(duration(job.seconds), DIM)}"
        if not job.passed:
            line += f"  ({f'step: {job.failed_step}' if job.failed_step else job.conclusion})"
        ui.line(line)
        if not job.passed:
            ui.line(f"    {job.url}")


def _show_reports(ui: Ui, commit: Commit, names: list[str], jobs: list[Job]) -> None:
    """The values that pls itself reported in the jobs, side by side."""
    values = []
    try:
        for name, job in zip(names, jobs, strict=True):
            path = f"/repos/{commit.repo}/check-runs/{job.id}/annotations?per_page=100"
            values.append((name, ci_report.parse(cast("list[dict]", _get(path)))))
    except CiUnknownError as e:
        ui.warning(f"no report: {e}")  # whether the CI passed, we know already
        return
    for line in ci_report.table(ui, values):
        ui.line(line)


def _fetch_runs(commit: Commit) -> list[Run]:
    data = _get(f"/repos/{commit.repo}/actions/runs?head_sha={commit.sha}&per_page=100")
    return [
        Run(id=run["id"], name=run["name"], status=run["status"], conclusion=run["conclusion"])
        for run in data["workflow_runs"]
    ]


def _fetch_jobs(commit: Commit, run: Run) -> list[Job]:
    data = _get(f"/repos/{commit.repo}/actions/runs/{run.id}/jobs?per_page=100")
    jobs = []
    for job in data["jobs"]:
        steps = job.get("steps") or []
        failed = [step["name"] for step in steps if step["conclusion"] not in (*PASSED, None)]
        jobs.append(
            Job(
                id=job["id"],
                name=job["name"],
                conclusion=job["conclusion"],
                seconds=_seconds_between(job["started_at"], job["completed_at"]),
                failed_step=failed[0] if failed else "",
                url=job["html_url"],
            )
        )
    return sorted(jobs, key=lambda job: job.name)


def _seconds_between(start: str | None, end: str | None) -> float:
    if not start or not end:
        return 0.0  # never started
    seconds = (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()
    return max(0.0, seconds)  # GitHub gives a skipped job odd times


def _get(path: str) -> dict:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "pls"}
    request = urllib.request.Request(API + path, headers=headers)
    try:
        with urllib.request.urlopen(
            request, timeout=REQUEST_TIMEOUT_S, context=_ssl_context()
        ) as response:
            return json.load(response)
    except urllib.error.HTTPError as e:
        raise CiUnknownError(_explain(e)) from None
    except (OSError, ValueError) as e:  # no network, timeout; no JSON (a proxy, say)
        raise CiUnknownError(f"cannot reach GitHub: {getattr(e, 'reason', e)}") from None


def _ssl_context() -> ssl.SSLContext:
    """Python's default with full verification, but on Windows without the
    intermediate certificates that Windows keeps (store "CA"). OpenSSL prefers
    them to the ones the server sends, even when they have expired."""
    if sys.platform != "win32":
        return ssl.create_default_context()
    roots = b"".join(
        certificate
        for certificate, encoding, trust in ssl.enum_certificates("ROOT")
        if encoding == "x509_asn"
        and (trust is True or (trust and ssl.Purpose.SERVER_AUTH.oid in trust))
    )
    context = ssl.create_default_context(cadata=roots)
    # With cadata Python skips this: it reads SSL_CERT_FILE, say for a company proxy.
    context.set_default_verify_paths()
    return context


def _explain(error: urllib.error.HTTPError) -> str:
    if error.code == 404:
        return "GitHub does not know this repository; pls ci works only for public ones"
    if error.headers.get("X-RateLimit-Remaining") == "0":
        reset = datetime.fromtimestamp(int(error.headers.get("X-RateLimit-Reset", "0")))
        return f"GitHub allows 60 requests per hour; the next ones at {reset:%H:%M}"
    return f"GitHub answered {error.code} {error.reason}"
