"""pls ci, with made-up answers from GitHub."""

from __future__ import annotations

import os
import ssl
import subprocess
import sys
import unittest

from project import Project

from pls_run.config.loader import load


class CiTest(unittest.TestCase):
    """pls ci, with recorded answers instead of GitHub."""

    def setUp(self) -> None:
        self.p = Project({"pls.yml": "tasks: {}\n", ".github/workflows/check.yml": "name: Check\n"})
        self.addCleanup(self.p.close)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", "git@github.com:someone/project.git")
        self.git("add", "-A")
        who = ("-c", "user.name=Test", "-c", "user.email=test@example.com")
        self.git(*who, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "first")

    def git(self, *args: str) -> None:
        subprocess.run(["git", *args], cwd=self.p.dir, check=True)

    def pushed(self) -> None:
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")

    @staticmethod
    def run_of(status: str, conclusion: str | None = None, name: str = "Check") -> dict:
        return {"id": 7, "name": name, "status": status, "conclusion": conclusion}

    @staticmethod
    def job(name: str, conclusion: str, step: str | None = None) -> dict:
        return {
            "id": 5,
            "name": name,
            "conclusion": conclusion,
            "started_at": "2026-12-23T23:16:47Z",
            "completed_at": "2026-12-23T23:17:49Z",
            "html_url": f"https://github.com/someone/project/job/{name}",
            "steps": [
                {"name": "Set up job", "conclusion": "success"},
                {"name": "pls check", "conclusion": step or conclusion},
                {"name": "coverage", "conclusion": "skipped"},
            ],
        }

    def ci(self, *answers: object) -> tuple[int, str, list[str]]:
        """Exit code, output and the requested paths, given GitHub's answers.
        At the end every job is asked for its annotations: [] if not given."""
        import io
        from unittest import mock

        from pls_run.builtins import ci
        from pls_run.ui.console import Ui

        out = io.StringIO()
        clock = iter(range(0, 100_000, 20))  # every look at the clock: 20 s later
        with (
            mock.patch.object(ci, "_get", side_effect=[*answers, *[[]] * 5]) as get,
            mock.patch.object(ci.time, "monotonic", lambda: next(clock)),
            mock.patch.object(ci.time, "sleep"),
        ):
            code = ci.ci(load(os.path.join(self.p.dir, "pls.yml")), Ui(out), [])
        return code, out.getvalue(), [call.args[0] for call in get.call_args_list]

    def test_waits_until_done(self) -> None:
        self.pushed()
        code, out, paths = self.ci(
            {"workflow_runs": []},  # just pushed
            {"workflow_runs": [self.run_of("queued")]},
            {"workflow_runs": [self.run_of("in_progress")]},
            {"workflow_runs": [self.run_of("completed", "success")]},
            {"jobs": [self.job("windows", "success"), self.job("ubuntu", "skipped")]},
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(out, "  OK ubuntu   1:02 min\n  OK windows  1:02 min\n")
        self.assertRegex(paths[0], r"^/repos/someone/project/actions/runs\?head_sha=[0-9a-f]{40}&")

    def test_reports_side_by_side(self) -> None:
        """What pls prints in GitHub Actions comes back as a table."""
        import re
        from urllib.parse import unquote

        from pls_run.core.ci_report import parse

        report = """
            tasks:
              coverage:
                run: 'PY total.py'
                report:
                  coverage: { match: 'total (.*)', min: MIN, unit: '%' }
                  lines: { match: total, take: count }
            """
        answers = []
        for minimum in ("90", "97"):
            p = Project(
                {"pls.yml": report.replace("MIN", minimum), "total.py": "print('total 96')"}
            )
            self.addCleanup(p.close)
            self.assertNotIn("::", p.pls("coverage").stdout)
            found = re.findall(
                r"(?m)^::(\w+) title=(.*?)::(.*)$", p.pls("coverage", GITHUB_ACTIONS="true").stdout
            )
            levels = {"notice": "notice", "error": "failure"}
            answers.append(
                [
                    {"annotation_level": levels[level], "title": unquote(t), "message": unquote(m)}
                    for level, t, m in found
                ]
            )
            # GitHub reads %0A as a line break, so a real % must be escaped.
            self.assertIn("coverage: 96%25", "".join(message for *_, message in found))
        self.assertEqual([v.name for v in parse(answers[1]) if v.missed], ["coverage"])
        exit_note = {"annotation_level": "failure", "title": "", "message": "Error: exit code 1"}
        answers[1].append(exit_note)
        jobs = [f"check ({name})" for name in ("linux, 3.11", "linux, 3.15", "windows, 3.15")]
        self.pushed()
        code, out, paths = self.ci(
            {"workflow_runs": [self.run_of("completed", "success")]},
            {"jobs": [self.job(name, "success") for name in jobs]},
            [],
            *answers,
        )
        self.assertEqual(code, 0, out)
        self.assertTrue(paths[-1].startswith("/repos/someone/project/check-runs/5/annotations"))
        lines = out.splitlines()[3:]
        self.assertEqual(
            lines[1:-1],
            [
                "report    linux, 3.15  windows, 3.15",
                lines[0],
                "coverage  96%          96% (expected at least 97)",
                "lines     1            1",
            ],
        )

    def test_reports_with_the_same_name_or_missing(self) -> None:
        import io

        from pls_run.core.ci_report import Value, table
        from pls_run.ui.console import Ui

        a = [Value("unit", "tests", "5", False), Value("ui", "tests", "2", False)]
        b = [Value("unit", "tests", "4", False)]
        lines = table(Ui(io.StringIO()), [("build", a), ("deploy (x)", b)])
        self.assertEqual(
            lines[1:-1],
            [
                "report       build  deploy (x)",
                lines[0],
                "unit: tests  5      4",
                "ui: tests    2      -",
            ],
        )

    def test_result_counts_even_without_reports(self) -> None:
        from pls_run.builtins.ci import CiUnknownError

        self.pushed()
        code, out, _ = self.ci(
            {"workflow_runs": [self.run_of("completed", "success")]},
            {"jobs": [self.job("ubuntu", "success")]},
            CiUnknownError("GitHub allows 60 requests per hour"),
        )
        self.assertEqual(code, 0)
        self.assertIn("no report: GitHub allows 60", out)

    def test_failed(self) -> None:
        self.pushed()
        runs = [self.run_of("completed", "failure"), self.run_of("completed", "success", "Pages")]
        code, out, _ = self.ci(
            {"workflow_runs": runs},
            {"jobs": [self.job("ubuntu", "failure"), self.job("windows", "cancelled", "success")]},
            {"jobs": [self.job("deploy", "success")]},
        )
        self.assertEqual(code, 1)
        self.assertIn("  X Check: ubuntu   1:02 min  (step: pls check)\n    https://git", out)
        self.assertIn("  X Check: windows  1:02 min  (cancelled)\n", out)
        self.assertIn("  OK Pages: deploy   1:02 min\n", out)

    def test_nothing_to_show(self) -> None:
        self.assertIn("not on GitHub yet; git push first", self.ci()[1])
        self.pushed()
        code, out, _ = self.ci(*[{"workflow_runs": []}] * 9)
        self.assertEqual(code, 1)
        self.assertIn("GitHub has no run for commit", out)
        self.git("remote", "set-url", "origin", "https://example.com/a/b.git")
        self.assertIn("no GitHub workflows here", self.ci()[1])

    def test_is_green(self) -> None:
        from unittest import mock

        from pls_run.builtins import ci

        self.pushed()
        green = self.run_of("completed", "success")
        with mock.patch.object(ci, "_get") as get:
            get.return_value = {"workflow_runs": [green]}
            self.assertTrue(ci.is_green(self.p.dir))
            for runs, message in [
                ([green, self.run_of("completed", "failure")], "CI failed"),
                ([green, self.run_of("in_progress")], "still running"),
                ([], "no run"),
            ]:
                get.return_value = {"workflow_runs": runs}
                with self.assertRaisesRegex(ci.CiError, message) as caught:
                    ci.is_green(self.p.dir)
                self.assertEqual(isinstance(caught.exception, ci.CiUnknownError), not runs)
        os.remove(os.path.join(self.p.dir, ".github", "workflows", "check.yml"))
        self.assertFalse(ci.is_green(self.p.dir))

    def test_github_does_not_answer(self) -> None:
        import urllib.error
        from email.message import Message
        from unittest import mock

        from pls_run.builtins import ci

        limit = Message()
        limit["X-RateLimit-Remaining"] = "0"
        limit["X-RateLimit-Reset"] = "1798106495"
        for error, message in [
            (urllib.error.HTTPError("", 404, "Not Found", Message(), None), "only for public"),
            (urllib.error.HTTPError("", 403, "Forbidden", limit, None), r"next ones at \d\d:\d\d"),
            (urllib.error.HTTPError("", 500, "Oops", Message(), None), "answered 500 Oops"),
            (urllib.error.URLError("no route"), "cannot reach GitHub: no route"),
            (TimeoutError("timed out"), "cannot reach GitHub: timed out"),
        ]:
            with (
                self.subTest(message),
                mock.patch("urllib.request.urlopen", side_effect=error),
                self.assertRaisesRegex(ci.CiUnknownError, message),
            ):
                ci._get("/x")

    def test_verifies_certificates(self) -> None:
        from pls_run.builtins import ci

        context = ci._ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    @unittest.skipUnless(sys.platform == "win32", "only Windows has certificate stores")
    def test_ignores_intermediate_certificates_of_windows(self) -> None:
        from unittest import mock

        from pls_run.builtins import ci

        server, other = ssl.Purpose.SERVER_AUTH.oid, ssl.Purpose.CLIENT_AUTH.oid
        stores = {
            "ROOT": [
                (b"all,", "x509_asn", True),
                (b"server,", "x509_asn", {server}),
                (b"other,", "x509_asn", {other}),
                (b"pkcs,", "pkcs_7_asn", True),
            ],
            "CA": [(b"intermediate,", "x509_asn", True)],
        }
        with (
            mock.patch("ssl.enum_certificates", side_effect=stores.get),
            mock.patch("ssl.create_default_context") as create,
        ):
            ci._ssl_context()
        create.assert_called_once_with(cadata=b"all,server,")

    def test_interrupted(self) -> None:
        import io
        from unittest import mock

        from pls_run.builtins import ci
        from pls_run.core.runner import Runner
        from pls_run.ui.console import Ui
        from pls_run.util.exitcodes import INTERRUPTED

        out = io.StringIO()
        with mock.patch.object(ci, "ci", side_effect=KeyboardInterrupt):
            code = Runner(load(os.path.join(self.p.dir, "pls.yml")), Ui(out)).run("ci", [])
        self.assertEqual(code, INTERRUPTED)
        self.assertIn("ci interrupted", out.getvalue())

    def test_refuses_arguments(self) -> None:
        self.assertEqual(self.p.pls("ci", "now").returncode, 2)
