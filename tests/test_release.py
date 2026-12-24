"""pls release, with a real git repo and remote in a temp folder."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest

from project import PY, SRC, Project

from pls_run.config.loader import load


class ReleaseTest(unittest.TestCase):
    def test_without_git(self) -> None:
        p = Project({"pls.yml": "tasks: {}\n", "CHANGELOG.md": "## 1.0 – First\n"})
        self.addCleanup(p.close)
        r = p.pls("release", PATH=p.dir)  # git cannot be found
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("pls release: git not found; install it", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_parse_changelog(self) -> None:
        from pls_run.builtins.release import ReleaseError, parse_changelog

        s = parse_changelog(
            "# Changelog\n\n## 2.1 – Claudy raids\n\n- one\n- two\n\n## 2.0 – Old\n- x\n"
        )
        self.assertEqual(
            (s.version, s.title, s.body, s.tag), ("2.1", "Claudy raids", "- one\n- two", "v2.1")
        )
        s = parse_changelog("## [v0.2.0] - Faster\n")
        self.assertEqual((s.version, s.title), ("0.2.0", "Faster"))
        self.assertEqual(parse_changelog("## 1.0\n").heading, "1.0")
        with self.assertRaisesRegex(ReleaseError, "Unreleased"):
            parse_changelog("## Unreleased\n- x\n## 1.0\n")
        with self.assertRaisesRegex(ReleaseError, "cannot read"):
            parse_changelog("## Version two\n")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.remote = os.path.join(self.tmp.name, "remote.git")
        self.work = os.path.join(self.tmp.name, "work")
        self.git("init", "-q", "--bare", "-b", "main", self.remote, cwd=self.tmp.name)
        self.git("clone", "-q", self.remote, self.work, cwd=self.tmp.name)
        for key, value in [
            ("user.name", "Test"),
            ("user.email", "test@example.com"),
            ("commit.gpgsign", "false"),
            ("tag.gpgSign", "false"),
        ]:
            self.git("config", key, value)
        self.git("checkout", "-q", "-b", "main")

    def git(self, *args: str, cwd: str | None = None) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.work,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()

    def commit(self, files: dict[str, str], message: str = "change") -> None:
        for name, text in files.items():
            with open(os.path.join(self.work, name), "w", encoding="utf-8") as f:
                f.write(textwrap.dedent(text).replace("PY", PY))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def release(self, answer: bool | None = True) -> tuple[int, str]:
        """`answer` to the question, None: really ask."""
        import contextlib
        import io
        from unittest import mock

        from pls_run.builtins import release as rel
        from pls_run.ui.console import Ui

        out = io.StringIO()
        config = load(os.path.join(self.work, "pls.yml"))
        # In the project, as always when pls runs: it shows paths relative to the
        # current directory, which fails on Windows if that is on another drive.
        confirm = rel._confirm if answer is None else mock.Mock(return_value=answer)
        with contextlib.chdir(self.work), mock.patch.object(rel, "_confirm", confirm):
            code = rel.release(config, Ui(out), [])
        return code, out.getvalue()

    def test_full_release(self) -> None:
        self.commit(
            {
                "pls.yml": "tasks:\n  check:\n    run: 'PY -c pass'\n",
                "CHANGELOG.md": "# Changelog\n\n## 1.0 – First\n\n- hello\n",
            }
        )
        self.git("push", "-q", "origin", "main")
        code, out = self.release()
        self.assertEqual(code, 0, out)
        self.assertIn("check succeeded", out)
        self.assertIn("released 1.0 – First", out)
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(self.git("rev-parse", "v1.0^{commit}", cwd=self.remote), head)
        self.assertEqual(self.git("rev-parse", "release", cwd=self.remote), head)
        self.assertEqual(
            self.git("tag", "-l", "--format=%(contents)", "v1.0"), "1.0 – First\n\n- hello"
        )

        # Same version again: refused. Unreleased: refused. Older version: refused.
        code, out = self.release()
        self.assertIn("tag v1.0 exists already", out)
        self.commit({"CHANGELOG.md": "## Unreleased\n- more\n\n## 1.0 – First\n"})
        self.assertIn("Unreleased", self.release()[1])
        self.commit({"CHANGELOG.md": "## 0.9 – Back\n"})
        self.assertIn("not newer than v1.0", self.release()[1])

        # Next version: release moves forward; answering no changes nothing.
        self.commit({"CHANGELOG.md": "## 1.1 – Second\n- more\n\n## 1.0 – First\n"})
        code, out = self.release(answer=False)
        self.assertEqual(code, 1)
        self.assertEqual(self.git("tag", "-l", "v1.1"), "")
        code, out = self.release()
        self.assertEqual(code, 0, out)
        self.assertEqual(
            self.git("rev-parse", "release", cwd=self.remote), self.git("rev-parse", "HEAD")
        )

    def test_refuses_dirty_or_failing_check(self) -> None:
        self.commit(
            {
                "pls.yml": "tasks:\n  check:\n    run: 'PY -c \"exit(1)\"'\n",
                "CHANGELOG.md": "## 1.0\n",
            }
        )
        with open(os.path.join(self.work, "new.txt"), "w") as f:
            f.write("x")
        self.assertIn("uncommitted changes", self.release()[1])
        os.remove(os.path.join(self.work, "new.txt"))
        code, out = self.release()
        self.assertEqual(code, 1)
        self.assertIn("check failed, nothing tagged", out)
        self.assertEqual(self.git("tag"), "")

    def ready(self) -> None:
        """A repo that could be released as 1.0."""
        self.commit({"pls.yml": "tasks: {}\n", "CHANGELOG.md": "## 1.0\n"})
        self.git("push", "-q", "origin", "main")

    def assert_refused(self, message: str) -> None:
        tags = self.git("tag"), self.git("tag", cwd=self.remote)
        code, out = self.release()
        self.assertEqual(code, 1, out)
        self.assertIn(message, out)
        self.assertEqual((self.git("tag"), self.git("tag", cwd=self.remote)), tags)

    def test_failed_push_leaves_no_tag(self) -> None:
        self.ready()
        nowhere = os.path.join(self.tmp.name, "nowhere.git")
        self.git("remote", "set-url", "--push", "origin", nowhere)
        code, out = self.release()
        self.assertNotEqual(code, 0)
        self.assertIn("push failed, nothing changed on origin", out)
        self.assertEqual(self.git("tag"), "")

        # So a second try works once the cause is gone.
        self.git("remote", "set-url", "--push", "origin", self.remote)
        code, out = self.release()
        self.assertEqual(code, 0, out)
        self.assertEqual(self.git("tag", cwd=self.remote), "v1.0")

    def test_refuses_without_changelog_or_version(self) -> None:
        self.commit({"pls.yml": "tasks: {}\n"})
        self.assert_refused("no CHANGELOG.md")
        self.commit({"CHANGELOG.md": "# Changelog\n"})
        self.assert_refused("no '## <version>' section")

    def test_refuses_other_branch(self) -> None:
        self.ready()
        self.git("checkout", "-q", "-b", "feature")
        self.assert_refused("on branch 'feature'")

    def test_refuses_when_remote_is_ahead_or_gone(self) -> None:
        self.ready()
        self.commit({"new.txt": "x"})
        self.git("push", "-q", "origin", "main")
        self.git("reset", "-q", "--hard", "HEAD~1")
        self.assert_refused("has commits you don't have")
        self.git("remote", "set-url", "origin", os.path.join(self.tmp.name, "nowhere.git"))
        self.assert_refused("git fetch origin failed")

    def test_refuses_when_release_branch_went_elsewhere(self) -> None:
        self.ready()
        self.git("checkout", "-q", "-b", "elsewhere")
        self.commit({"new.txt": "x"})
        self.git("push", "-q", "origin", "elsewhere:release")
        self.git("checkout", "-q", "main")
        self.assert_refused("origin/release is not an ancestor of main")

    def test_ci_must_be_green(self) -> None:
        from unittest import mock

        from pls_run.builtins import ci
        from pls_run.builtins import release as rel

        self.commit({"pls.yml": "tasks: {}\n", "CHANGELOG.md": "## 1.0 – First\n"})
        self.git("push", "-q", "origin", "main")
        for error in (ci.CiError("CI failed (Check)"), ci.CiError("CI is still running")):
            with mock.patch.object(ci, "is_green", side_effect=error):
                code, out = self.release()
            self.assertEqual(code, 1)
            self.assertIn(f"pls release: {error}", out)
            self.assertEqual(self.git("tag", "-l"), "")

        # Not knowing does not stop a release, but then Enter alone is a no.
        for result, enter_means_yes in [
            (ci.CiUnknownError("cannot reach GitHub: down"), False),
            ([True], True),
            ([False], True),  # no CI at all
        ]:
            with (
                self.subTest(result=result),
                mock.patch.object(ci, "is_green", side_effect=result),
                mock.patch.object(rel.Ui, "confirm", return_value=False) as confirm,
                mock.patch.object(rel, "interactive", return_value=True),
            ):
                out = self.release(answer=None)[1]
                self.assertEqual(confirm.call_args.args[1], enter_means_yes)
                self.assertEqual("could not check the CI: cannot reach" in out, not enter_means_yes)
                self.assertEqual("CI ✓" in out.replace("OK", "✓"), result == [True])

    def test_yes_or_enter_releases(self) -> None:
        import io
        from unittest import mock

        from pls_run.builtins import release as rel
        from pls_run.ui.console import Ui

        for answer, expected in [
            ("y", True),
            (" Yes ", True),
            ("ja", True),
            ("", True),
            ("n", False),
            ("yess", False),
            (EOFError, False),
            (KeyboardInterrupt, False),
        ]:
            with (
                mock.patch.object(rel, "interactive", return_value=True),
                mock.patch("builtins.input", side_effect=[answer]),
            ):
                self.assertIs(rel._confirm(Ui(io.StringIO()), "Tag?", True), expected, answer)

    def test_refuses_without_terminal(self) -> None:
        self.commit({"pls.yml": "tasks: {}\n", "CHANGELOG.md": "## 1.0\n"})
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1")
        r = subprocess.run(
            [sys.executable, "-m", "pls_run", "release"],
            cwd=self.work,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(r.returncode, 1)
        self.assertIn("only runs from a terminal", r.stderr)
        self.assertEqual(self.git("tag"), "")
