"""Running tasks: dependencies, buffered output, summary."""

from __future__ import annotations

import codecs
import os
import shutil
import subprocess
import sys
import threading
import time

from ..config import commands
from ..config.model import LIVE, ON_ERROR, STREAM, Config, ConfigError, Task
from ..ui.console import BOLD, DIM, GREEN, RED, YELLOW, Ui
from ..ui.terminal import is_terminal
from ..ui.text import duration
from ..util.exitcodes import INTERRUPTED, NOT_FOUND, TIMED_OUT
from ..util.state import state_dir
from . import timings
from .cache import Cache, fingerprint

TYPE_CHECKING = False  # not from typing: slow to import (docs/decisions.md)
if TYPE_CHECKING:
    from typing import BinaryIO

    from .nice import Limit

TAIL_LINES = 50  # lines of output shown when a command fails
# A task known to be shorter gets no status line: it would only flicker (Dani,
# 23.12.2026). Without an earlier run, or when it takes longer than usual, the
# line appears after this time.
SHORT_TASK_S = 1.0
STATUS_INTERVAL_S = 0.1  # how often the status line is redrawn
READ_BYTES = 65536  # at most this much output at once
# After Ctrl+C: how long a command may take to stop, and then how long to wait
# for the rest of its output (not longer, a grandchild may hold the pipe).
STOP_TIMEOUT_S = 3
LAST_OUTPUT_S = 1


class Outcome:  # a plain class, not a dataclass: see Task in config/model.py
    def __init__(
        self, ok: bool, code: int = 0, seconds: float = 0.0, skipped: bool = False
    ) -> None:
        self.ok = ok
        self.code = code
        self.seconds = seconds
        self.skipped = skipped  # up to date


class Interrupted(Exception):
    """Ctrl+C. `output` is what the command had printed, if pls collected it."""

    def __init__(self, output: bytes = b"") -> None:
        super().__init__()
        self.output = output


# --- Public API ---------------------------------------------------------------


def plan(config: Config, name: str) -> list[Task]:
    """The task and its dependencies, each once, dependencies first."""
    order: list[Task] = []
    done: set[str] = set()

    def visit(n: str, path: list[str]) -> None:
        if n in done:
            return
        if n in path:
            raise ConfigError("dependency cycle: " + " -> ".join(path + [n]))
        task = config.tasks[n]
        for dep in task.deps:
            visit(dep, path + [n])
        done.add(n)
        order.append(task)

    visit(name, [])
    return order


def stop(proc: subprocess.Popen[bytes]) -> None:
    """After Ctrl+C: it reaches the command, too (same console), so give it a
    moment to end by itself."""
    try:
        proc.wait(timeout=STOP_TIMEOUT_S)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        proc.kill()
        proc.wait()


class Runner:
    def __init__(
        self,
        config: Config,
        ui: Ui,
        verbose: bool = False,
        force: bool = False,
        limit: Limit | None = None,
    ) -> None:
        self.config = config
        self.ui = ui
        self.verbose = verbose
        self.force = force
        self.limit = limit  # --nice: for the whole run, with the deps
        self.cache = Cache(config.root)
        # (task name, rows) of every task with a report, shown together above
        # the last line (docs/design/report.md).
        self.reports: list[tuple[str, list[dict]]] = []

    def run(self, name: str, args: list[str]) -> int:
        tasks = plan(self.config, name)
        start = time.perf_counter()
        several = len(tasks) > 1
        outcome = Outcome(ok=True)  # there is always a task, but ty cannot know
        running = name
        try:
            if self.limit:
                self.limit.start()
            for task in tasks:
                running = task.name
                outcome = self._run_task(task, args if task.name == name else [])
                if several and (task.commands or not outcome.ok):
                    self._task_line(task, outcome)
                if not outcome.ok:
                    break
            if self.limit:
                self.limit.stop()
        except (Interrupted, KeyboardInterrupt):  # the second one between two commands
            if self.limit and self.limit.timed_out:
                return self._timed_out(self.limit, name)
            self._summary(
                f"{self.ui.warn} {running} interrupted",
                f"after {duration(time.perf_counter() - start)}, ended {_now()}",
                YELLOW,
                BOLD,
            )
            return INTERRUPTED
        self._show_reports(name)
        if not outcome.ok:
            self._summary(
                f"{self.ui.fail} {name} FAILED",
                f"after {duration(time.perf_counter() - start)}, ended {_now()}",
                RED,
                BOLD,
            )
            return outcome.code or 1
        if not self.config.tasks[name].summary:
            return 0
        if not several and outcome.skipped:
            self._summary(f"{self.ui.ok} {name} is up to date", f"checked {_now()}", GREEN)
        else:
            self._summary(
                f"{self.ui.ok} {name} succeeded",
                f"took {duration(time.perf_counter() - start)}, ended {_now()}",
                GREEN,
            )
        return 0

    def _timed_out(self, limit: Limit, name: str) -> int:
        from . import nice

        if not limit.wait_until_ended():
            self.ui.error("pls: some processes could not be ended and may still run")
        self._summary(
            f"{self.ui.warn} nice timed out at the limit of {nice.shown(limit.seconds)}",
            f"ended {_now()}",
            YELLOW,
            BOLD,
        )
        option = f"--limit {nice.longer(limit.seconds)}"
        again = f"pls nice {option} ..." if name == "nice" else f"pls --nice {option} {name}"
        self.ui.note(f"  longer: {again}")
        return TIMED_OUT

    def _summary(self, result: str, detail: str, *codes: str) -> None:
        """The last line: the result in color, the details in gray so that
        they do not distract from it."""
        self.ui.line(self.ui.paint(result, *codes) + " " + self.ui.paint(f"({detail})", DIM))

    def _show_reports(self, name: str) -> None:
        """All reports in one block above the last line, so that the last
        line alone still says whether it worked (Dani). Titled with the task
        that was called, also when the values come from its deps."""
        if not self.reports:
            return
        from . import report

        for text in report.render(self.ui, name, self.reports, self._log_shown):
            self.ui.line(text)
        from . import ci_report

        if ci_report.in_github_actions():
            for text in ci_report.annotations(self.reports):
                print(text, flush=True)  # GitHub reads them from the output

    def _log_path(self, task_name: str) -> str:
        return os.path.join(state_dir(self.config.root), "logs", f"{task_name}.log")

    def _log_shown(self, task_name: str) -> str:
        return os.path.relpath(self._log_path(task_name), os.getcwd()).replace(os.sep, "/")

    def _task_line(self, task: Task, outcome: Outcome) -> None:
        ui = self.ui
        took = ui.paint(duration(outcome.seconds), DIM)
        if outcome.skipped:
            ui.line(f"  {ui.paint(ui.ok, GREEN)} {task.name}  {ui.paint('up to date', DIM)}")
        elif outcome.ok:
            ui.line(f"  {ui.paint(ui.ok, GREEN)} {task.name}  {took}")
        else:
            ui.line(f"  {ui.paint(ui.fail, RED)} {task.name}  {took}")

    # --- One task -------------------------------------------------------------

    def _run_task(self, task: Task, args: list[str]) -> Outcome:
        if task.action is not None:
            start = time.perf_counter()
            try:
                code = task.action(self.config, self.ui, args)
            except KeyboardInterrupt:
                raise Interrupted() from None
            return Outcome(ok=code == 0, code=code, seconds=time.perf_counter() - start)
        if not task.commands:
            return Outcome(ok=True)
        # Extra arguments change the result, so such runs never use the cache.
        use_cache = bool(task.sources) and not args
        digest = fingerprint(task, self.config.root) if use_cache else ""
        if use_cache and not self.force and self.cache.up_to_date(task, digest):
            rows = self.cache.report(task) if task.report else None
            if rows:
                self.reports.append((task.name, rows))  # from the last run
            return Outcome(ok=True, skipped=True)

        mode = LIVE if self.verbose else task.output
        if mode == LIVE and task.report:
            # -v: a report needs to read the output, live never does
            # (pls.yml cannot say live with a report, validation.py refuses it).
            mode = STREAM
        if mode == STREAM and not self._terminal() and not task.report:
            # Without a terminal there is no status line, and the output is
            # best passed on untouched (no forced colors in a file or pipe).
            # A report still needs the pipe.
            mode = LIVE
        root = self.config.root
        timing_key = timings.key(task.name, args)
        expected = None if mode == LIVE else timings.estimate(root, timing_key)
        log_path = self._log_path(task.name)
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        start = time.perf_counter()
        collected: list[bytes] = []  # output of all commands, for the report
        with open(log_path, "wb") as log:
            for i, line in enumerate(task.commands):
                extra = args if i == len(task.commands) - 1 else []
                log.write(f"$ {line}{' ' + ' '.join(extra) if extra else ''}\n".encode())
                log.flush()
                try:
                    code, output = self._run_command(task, line, extra, mode, log, start, expected)
                except Interrupted as e:
                    # Why was it stopped? Perhaps it seemed to hang: the last
                    # lines often say what it waited for (Dani, 22.12.2026).
                    if mode == ON_ERROR and e.output:
                        self._show_failure(task, line, e.output, log_path)
                    raise
                collected.append(output)
                if code != 0:
                    seconds = time.perf_counter() - start
                    if use_cache:
                        self.cache.forget(task)
                    # Missing values are not judged: the command may have
                    # stopped before printing them.
                    self._evaluate(task, collected, judge_missing=False)
                    if mode == ON_ERROR:  # otherwise the output is on screen already
                        self._show_failure(task, line, output, log_path)
                    return Outcome(ok=False, code=code, seconds=seconds)
        seconds = time.perf_counter() - start
        rows = self._evaluate(task, collected, judge_missing=True)
        if rows is not None:
            from . import report

            if report.failed(rows):
                # The command worked, an expectation did not: the report says
                # what is wrong, so no output tail (Dani, 21.12.2026).
                if use_cache:
                    self.cache.forget(task)
                return Outcome(ok=False, code=1, seconds=seconds)
            rows = report.stored(rows)
        if use_cache:
            self.cache.remember(task, digest, rows)
        # Only successful runs: a failure often stops early and would make
        # the next estimate too short.
        timings.record(root, timing_key, seconds)
        return Outcome(ok=True, seconds=seconds)

    def _terminal(self) -> bool:
        """Does pls write to a terminal (status line, forced colors)?"""
        return self.ui.tty and is_terminal(sys.stdout)

    def _evaluate(
        self, task: Task, collected: list[bytes], judge_missing: bool
    ) -> list[dict] | None:
        """The report rows of a task, kept for the end; None without report."""
        if not task.report:
            return None
        from . import report

        text = b"".join(collected).decode("utf-8", errors="replace")
        try:
            rows = report.evaluate(
                task.report, text, judge_missing, f"{task.origin}: task '{task.name}'"
            )
        except report.ReportError as e:
            raise ConfigError(str(e)) from None
        self.reports.append((task.name, rows))
        return rows

    def _command(self, task: Task, line: str, extra: list[str]) -> str | list[str] | None:
        """What to hand to subprocess: a shell string or an argument list."""
        if task.shell:
            return (line + " " + commands.quote_for_shell(extra)) if extra else line
        argv = commands.split(line) + extra
        exe = shutil.which(argv[0])
        if exe is None:
            return None
        return [exe] + argv[1:]

    def _run_command(
        self,
        task: Task,
        line: str,
        extra: list[str],
        mode: str,
        log: BinaryIO,
        start: float,
        expected: float | None,
    ) -> tuple[int, bytes]:
        cmd = self._command(task, line, extra)
        if cmd is None:
            message = f"command not found: {commands.split(line)[0]}\n".encode()
            log.write(message)
            if mode != ON_ERROR:  # on-error shows it with the failure output
                self.ui.error(message.decode().rstrip())
            return NOT_FOUND, message
        root = self.config.root
        if mode == LIVE:
            self.ui.clear_status()
            proc = subprocess.Popen(cmd, cwd=root, shell=task.shell)
            return self._wait(proc), b""

        stream = mode == STREAM
        env = None
        if (
            stream
            and self._terminal()
            and "FORCE_COLOR" not in os.environ
            and "NO_COLOR" not in os.environ
        ):
            # The command now writes into a pipe and would leave out its
            # colors; many tools (Node among them) keep them with FORCE_COLOR.
            # Only here: pls itself writes to a terminal (see _run_task), and
            # a FORCE_COLOR or NO_COLOR of the user's own is left alone.
            env = dict(os.environ, FORCE_COLOR="1")
        proc = subprocess.Popen(
            cmd,
            cwd=root,
            shell=task.shell,
            env=env,
            # Buffered tasks cannot ask questions; streamed ones can.
            stdin=None if stream else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        pipe = proc.stdout
        assert pipe is not None  # because of stdout=PIPE
        chunks: list[bytes] = []
        keep = not stream or bool(task.report)  # for the failure output or the report
        # Incremental, so that a character split between two reads stays whole.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")

        def read() -> None:
            fd = pipe.fileno()
            while True:
                data = os.read(fd, READ_BYTES)
                if not data:
                    break
                log.write(data)
                if stream:
                    self.ui.echo(decoder.decode(data))
                if keep:
                    chunks.append(data)
            if stream:
                self.ui.echo(decoder.decode(b"", final=True))

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            if expected is None or expected < SHORT_TASK_S:
                reader.join(max(0.0, start + SHORT_TASK_S - time.perf_counter()))
            while reader.is_alive():
                ui = self.ui
                progress = ui.progress(time.perf_counter() - start, expected)
                ui.status(f"… {task.name}  {progress}  {ui.paint(line, DIM)}")
                reader.join(STATUS_INTERVAL_S)  # returns at once when the output ends
        except KeyboardInterrupt:
            stop(proc)
            reader.join(LAST_OUTPUT_S)
            raise Interrupted(b"".join(chunks)) from None
        finally:
            if not reader.is_alive():  # the reader still uses it otherwise
                pipe.close()
                if stream:
                    self.ui.end_echo()
        self.ui.clear_status()
        return self._wait(proc), b"".join(chunks)

    def _wait(self, proc: subprocess.Popen[bytes]) -> int:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            stop(proc)
            raise Interrupted() from None

    def _show_failure(self, task: Task, line: str, output: bytes, log_path: str) -> None:
        ui = self.ui
        lines = output.decode("utf-8", errors="replace").splitlines()
        shown = lines[-TAIL_LINES:]
        rel_log = os.path.relpath(log_path, os.getcwd()).replace(os.sep, "/")
        header = f"── {task.name}: {line}"
        if len(lines) > len(shown):
            header += f"  (last {len(shown)} of {len(lines)} lines, all in {rel_log})"
        ui.line(ui.paint(header, YELLOW))
        sys.stdout.write("\n".join(shown) + ("\n" if shown else ""))
        sys.stdout.flush()
        ui.line(ui.paint(f"── log: {rel_log}", YELLOW))


# --- Internals ----------------------------------------------------------------


def _now() -> str:
    # In every summary, so that whoever reads the output later knows when it
    # was: Dani, and Claude, who has no clock of its own (wish of 20.12.2026).
    return time.strftime("%Y-%m-%d %H:%M:%S")
