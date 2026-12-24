"""Run times, progress bar and status line."""

from __future__ import annotations

import os
import unittest

from project import Project

from pls_run.config.loader import load


class TimingsTest(unittest.TestCase):
    """Earlier run times for the progress bar (.pls/timings.json)."""

    def test_successful_runs_are_kept_per_arguments(self) -> None:
        from pls_run.core.timings import estimate

        p = Project("""\
            tasks:
              ok:
                run: 'PY -c pass'
              bad:
                run: 'PY -c "raise SystemExit(1)"'
            """)
        self.addCleanup(p.close)
        self.assertIsNone(estimate(p.dir, "ok"))
        p.pls("ok")
        p.pls("ok", "--x", "1")
        p.pls("bad")
        self.assertIsNotNone(estimate(p.dir, "ok"))
        self.assertIsNotNone(estimate(p.dir, "ok --x 1"))
        self.assertIsNone(estimate(p.dir, "bad"))  # a failure is not a timing

    def test_median_of_the_last_runs(self) -> None:
        from pls_run.core.timings import ESTIMATE_RUNS, KEEP_KEYS, estimate, record

        p = Project({})
        self.addCleanup(p.close)
        for s in [100, 1, 2, 30, 3, 4]:  # 100 is too old, 30 is an outlier
            record(p.dir, "t", s)
        self.assertEqual(estimate(p.dir, "t"), 3)
        self.assertEqual(ESTIMATE_RUNS, 5)
        for i in range(KEEP_KEYS):
            record(p.dir, f"other {i}", 1)
        self.assertIsNone(estimate(p.dir, "t"))  # the least recent key went first
        self.assertEqual(estimate(p.dir, f"other {KEEP_KEYS - 1}"), 1)

    def test_timings_table(self) -> None:
        import json

        from pls_run.core.timings import KEEP_RUNS, record

        p = Project({"pls.yml": "tasks: {}\n"})
        self.addCleanup(p.close)
        self.assertIn("no timings yet", p.pls("timings").stderr)
        for s in [10, 12, 50]:
            record(p.dir, "test", s)
        record(p.dir, "simulate --stats 100", 20)
        record(p.dir, "typecheck", 2)
        record(p.dir, "build", 0.3)
        out = p.pls("timings").stderr
        lines = out.splitlines()
        self.assertRegex(lines[0], r"^task +│ median +min +max +runs +last run$")
        self.assertRegex(lines[1], r"^─+┼─+$")
        self.assertEqual(len(lines[1]), len(lines[2]))
        # Slowest median first: 20 s, then test (12 s, though one run took 50).
        self.assertRegex(
            lines[2],
            r"^simulate --stats 100 │ 20\.0 s  ━{20}  20\.0 s  20\.0 s +1  "
            r"\d{4}-\d\d-\d\d \d\d:\d\d$",
        )
        self.assertRegex(lines[3], r"^test +│ 12\.0 s  ━{12}─{8}  10\.0 s  50\.0 s +3  ")
        self.assertRegex(lines[4], r"^typecheck +│  2\.0 s  ━━─{18} ")
        self.assertIn("(1 more under 1 s, show them with --min 0)", out)
        self.assertNotIn("succeeded", out)  # only a table, no summary line
        self.assertIn("build ", p.pls("timings", "--min", "0").stderr)
        self.assertNotIn("simulate", p.pls("timings", "te").stderr)  # prefix
        out = p.pls("timings", "1").stderr
        self.assertNotIn("test ", out)
        self.assertIn("(2 more, show them with: pls timings 3)", out)
        bad = p.pls("timings", "--min")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("timings FAILED", bad.stderr)  # failures still say so

        import io

        from pls_run.builtins.tasks import _timings_table
        from pls_run.core.timings import table
        from pls_run.ui.console import Ui

        ascii_out = io.StringIO()  # no UTF-8 there
        _timings_table(Ui(ascii_out), table(p.dir)[0])
        self.assertRegex(ascii_out.getvalue(), r"^task +\| median.*\n-+\+-+\nsimulate")
        # Old runs drop out.
        for _ in range(KEEP_RUNS + 3):
            record(p.dir, "test", 1)
        with open(os.path.join(p.dir, ".pls", "timings.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["test"]["runs"], [1] * KEEP_RUNS)

    def test_reset(self) -> None:
        from pls_run.core.timings import estimate, record

        p = Project({"pls.yml": "tasks: {}\n"})
        self.addCleanup(p.close)
        for k in ["test", "test --fast", "typecheck"]:
            record(p.dir, k, 5)
        self.assertEqual(p.pls("timings", "--reset", "--min", "5").returncode, 2)
        self.assertIsNotNone(estimate(p.dir, "test"))  # refused: nothing lost
        r = p.pls("timings", "--reset", "test")
        self.assertIn("reset timings of 2 task(s): test, test --fast", r.stderr)
        self.assertIsNone(estimate(p.dir, "test --fast"))
        self.assertIsNotNone(estimate(p.dir, "typecheck"))
        self.assertIn(
            "nothing to reset (no task starts with test)",
            p.pls("timings", "--reset", "test").stderr,
        )
        self.assertIn("reset timings of 1 task(s)", p.pls("timings", "--reset").stderr)
        self.assertIsNone(estimate(p.dir, "typecheck"))

    def test_first_format_still_read(self) -> None:
        from pls_run.core.timings import estimate, record
        from pls_run.util.state import write_json

        p = Project({})
        self.addCleanup(p.close)
        write_json(p.dir, "timings.json", {"t": [4, 5, 6]})  # before 20.12.2026 evening
        self.assertEqual(estimate(p.dir, "t"), 5)
        record(p.dir, "t", 7)
        self.assertEqual(estimate(p.dir, "t"), 5.5)

    def test_progress_text(self) -> None:
        import io

        from pls_run.ui.console import Ui

        ui = Ui(io.StringIO())  # no UTF-8 and no colors there: the ASCII bar
        # Fixed widths, so that the command after it does not move.
        self.assertEqual(ui.progress(4.2, None), "4.2 s    ")
        self.assertEqual(ui.progress(4.2, 10), "########------------ 42%  ETA 6 s      ")
        self.assertEqual(ui.progress(0.5, 10), "#-------------------  5%  ETA 10 s     ")
        self.assertEqual(ui.progress(9.9, 10), "###################- 99%  ETA 1 s      ")
        self.assertEqual(ui.progress(12.3, 100), "##------------------ 12%  ETA 1:28 min ")
        self.assertEqual(
            ui.progress(12.3, 10), "###################- 99%  longer than usual, 13 s so far     "
        )
        widths = {len(ui.progress(e, 3600)) for e in [0.1, 3000, 3599]}
        self.assertEqual(len(widths), 1)

    def test_echo_and_status_line(self) -> None:
        """output: stream: the command's output goes above the status line,
        and the status line never lands behind a half line."""
        import io
        from unittest import mock

        from pls_run.ui.console import Ui

        class Tty(io.StringIO):
            def isatty(self) -> bool:
                return True

        screen = Tty()  # stdout and stderr on the same terminal
        with mock.patch("sys.stdout", screen), mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            ui = Ui(screen)
            ui.status("A")
            ui.echo("one\nhalf")  # clears the status line first
            ui.status("B")  # skipped: it would land behind "half"
            ui.echo(" done\n")
            ui.status("C")
            ui.echo("last")
            ui.end_echo()  # finishes the half line
        self.assertEqual(
            screen.getvalue().replace("\033[?7l", "").replace("\033[?7h", ""),
            "\r\033[JA\r\r\033[Jone\nhalf done\n\r\033[JC\r\r\033[Jlast\n",
        )

    def test_status_line_waits_at_its_start(self) -> None:
        """So that it can be erased even after the terminal has wrapped it."""
        import io
        from unittest import mock

        from pls_run.ui.console import Ui

        class Tty(io.StringIO):
            def isatty(self) -> bool:
                return True

        screen = Tty()
        with mock.patch.dict(os.environ, {"NO_COLOR": "1", "COLUMNS": "10"}):
            ui = Ui(screen)
            ui.status("x" * 40)
            ui.clear_status()
            ui.clear_status()  # nothing left to erase
        # Without automatic wrapping, in case the terminal is narrower by now.
        self.assertEqual(
            screen.getvalue(), "\r\033[J\033[?7l" + "x" * 8 + "…\033[?7h\r" + "\r\033[J"
        )

    def test_no_status_line_for_short_tasks(self) -> None:
        import contextlib
        import io
        from unittest import mock

        from pls_run.core import runner, timings
        from pls_run.ui.console import Ui

        p = Project("tasks:\n  a:\n    run: 'PY -c \"import time; time.sleep(0.3)\"'\n")
        self.addCleanup(p.close)
        config = load(os.path.join(p.dir, "pls.yml"))
        for expected_s, limit_s, shown in [
            (5, 60, False),
            (90, 60, True),  # at once
            (None, 60, False),  # first run
            (0.01, 0.1, True),  # longer than usual
        ]:
            with (
                self.subTest(expected_s=expected_s, limit_s=limit_s),
                mock.patch.object(runner, "SHORT_TASK_S", limit_s),
                mock.patch.object(timings, "estimate", return_value=expected_s),
                mock.patch.object(Ui, "status") as status,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(runner.Runner(config, Ui(io.StringIO())).run("a", []), 0)
                self.assertEqual(status.called, shown)

    def test_clip_counts_only_visible_characters(self) -> None:
        from pls_run.ui.text import clip

        red = "\033[31mabc\033[0m"
        self.assertEqual(clip(red + "def", 6), red + "def")  # fits exactly
        self.assertEqual(clip(red + "def", 5), red + "d…\033[0m")
        self.assertEqual(clip(red + "def", 3), "\033[31mab\033[0m…\033[0m")
        self.assertEqual(clip("abcdef", 4), "abc…")
