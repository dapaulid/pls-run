"""Up-to-date tasks and stored state."""

from __future__ import annotations

import os
import unittest

from project import Project

from pls_run.config.loader import load


class TaskCacheTest(unittest.TestCase):
    def test_two_runs_at_once_keep_a_failure(self) -> None:
        # Run A starts, run B fails task x and forgets it, then A finishes y.
        # A must not write back the x entry it read at its start, or the
        # failed x would count as up to date.
        from pls_run.config.model import Task
        from pls_run.core.cache import Cache

        p = Project({})
        self.addCleanup(p.close)
        x, y = Task("x", "pls.yml"), Task("y", "pls.yml")
        Cache(p.dir).remember(x, "fp-x")
        a, b = Cache(p.dir), Cache(p.dir)
        b.forget(x)
        a.remember(y, "fp-y")
        fresh = Cache(p.dir)
        self.assertFalse(fresh.up_to_date(x, "fp-x"))
        self.assertTrue(fresh.up_to_date(y, "fp-y"))


class FailedWriteTest(unittest.TestCase):
    """The .pls/ folder cannot be written (read-only, disk full)."""

    def setUp(self) -> None:
        self.p = Project("tasks:\n  a:\n    run: 'x'\n")
        self.addCleanup(self.p.close)

    def test_old_file_survives_and_no_temp_file_stays(self) -> None:
        from unittest import mock

        from pls_run.util.state import read_json, write_json

        write_json(self.p.dir, "x.json", {"old": 1})
        with (
            mock.patch("pls_run.util.state.os.replace", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            write_json(self.p.dir, "x.json", {"new": 2})
        self.assertEqual(read_json(self.p.dir, "x.json"), {"old": 1})
        self.assertEqual(
            sorted(os.listdir(os.path.join(self.p.dir, ".pls"))), [".gitignore", "x.json"]
        )

    def test_only_a_speed_up_is_lost(self) -> None:
        from unittest import mock

        from pls_run.core import timings

        with mock.patch("pls_run.util.state.os.replace", side_effect=PermissionError):
            self.assertIn("a", load(os.path.join(self.p.dir, "pls.yml")).tasks)
            timings.record(self.p.dir, "a", 1.0)

    def test_forgetting_a_failed_task_must_not_fail_silently(self) -> None:
        # Else the old entry survives and the failed task counts as up to date.
        from unittest import mock

        from pls_run.config.model import Task
        from pls_run.core.cache import Cache

        cache, task = Cache(self.p.dir), Task("a", "pls.yml")
        cache.forget(task)  # never remembered: nothing to do
        cache.remember(task, "fp")
        with (
            mock.patch("pls_run.util.state.os.replace", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            cache.forget(task)
