"""pls push, with a real git repo and remote in a temp folder."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest

from pls_run.config.loader import load


class PushTest(unittest.TestCase):
    """pls push, to a remote in a temp dir; the CI is replaced."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.remote = os.path.join(self.tmp.name, "remote.git")
        self.work = os.path.join(self.tmp.name, "work")
        self.git("init", "-q", "--bare", "-b", "main", self.remote, cwd=self.tmp.name)
        self.git("init", "-q", "-b", "main", self.work, cwd=self.tmp.name)
        self.git("remote", "add", "origin", self.remote)
        with open(os.path.join(self.work, "pls.yml"), "w", encoding="utf-8") as f:
            f.write("tasks: {}\n")
        self.git("add", "-A")
        self.commit()

    def git(self, *args: str, cwd: str | None = None) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.work,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(self) -> None:
        who = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
        self.git(*who, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "x")

    def push(self, ci_result: object = None, terminal: bool = True) -> tuple[int, str, bool]:
        """Exit code, output, and whether it looked at the CI."""
        import io
        from unittest import mock

        from pls_run.builtins import push
        from pls_run.ui.console import Ui

        out = io.StringIO()
        with (
            mock.patch.object(push, "interactive", return_value=terminal),
            mock.patch.object(push.ci, "wait_and_show", side_effect=[ci_result]) as wait,
        ):
            code = push.push(load(os.path.join(self.work, "pls.yml")), Ui(out), [])
        return code, out.getvalue(), wait.called

    def remote_has_all(self) -> bool:
        refs = self.git("for-each-ref", "--format=%(objectname)", "refs/heads", cwd=self.remote)
        return refs == self.git("rev-parse", "HEAD")

    def test_pushes_then_shows_the_ci(self) -> None:
        self.git("push", "-q", "-u", "origin", "main")
        self.commit()
        self.commit()
        self.assertEqual(self.push(True), (0, "pushed 2 commit(s)\n", True))
        self.assertTrue(self.remote_has_all())
        self.assertEqual(self.push(False), (1, "nothing to push\n", True))

    def test_push_counts_even_if_the_ci_is_unknown(self) -> None:
        from pls_run.builtins import ci

        self.git("push", "-q", "-u", "origin", "main")
        self.assertEqual(self.push(None)[0], 0)  # a project without CI
        code, out, _ = self.push(ci.CiUnknownError("cannot reach GitHub: down"))
        self.assertEqual(code, 0)
        self.assertIn("could not check the CI: cannot reach GitHub: down", out)
        self.assertEqual(self.push(ci.CiError("not on GitHub yet"))[0], 1)

    def test_failed_push_does_not_look_at_the_ci(self) -> None:
        code, out, looked = self.push(True)  # no upstream branch yet
        self.assertNotEqual(code, 0)
        self.assertIn("git push failed", out)
        self.assertFalse(looked)

    def test_only_a_person_pushes(self) -> None:
        self.git("push", "-q", "-u", "origin", "main")
        self.commit()
        code, out, _ = self.push(True, terminal=False)
        self.assertEqual(code, 1)
        self.assertIn("only runs from a terminal", out)
        self.assertFalse(self.remote_has_all())
