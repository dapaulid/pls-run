"""tools/bench.py, with small benchmarks of our own in a temp folder."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from project import SRC, Project

TOOL = os.path.join(os.path.dirname(SRC), "tools", "bench.py")

BENCH = """\
def setup():
    open("ready", "w").close()

def bench_quick():
    '''Needs the setup.'''
    open("ready").close()

def bench_import():
    import wave

def bench_broken():
    raise RuntimeError("no luck")

def helper():
    raise RuntimeError("never called")
"""


class BenchTest(unittest.TestCase):
    def bench(self, *args: str) -> subprocess.CompletedProcess:
        p = Project({"benchmarks/bench_demo.py": BENCH})
        self.addCleanup(p.close)
        return self.run_in(p, *args)

    def run_in(self, p: Project, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, TOOL, *args],
            cwd=p.dir,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )

    def test_times(self) -> None:
        r = self.bench("quick")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"(?m)^quick +\d+  Needs the setup\.$")
        self.assertNotIn("import", r.stdout)
        self.assertIn("median of 10 runs; no origin/release", r.stdout)

    def test_profile(self) -> None:
        r = self.bench("--profile", "import")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, r"\(loading modules\) +see imports +\d+")
        self.assertRegex(r.stdout, r"(?m)^wave +\d+\.\d +\d+\.\d$")

    def test_failures(self) -> None:
        r = self.bench("broken")
        self.assertEqual(r.returncode, 1)
        self.assertIn("bench_demo.bench_broken failed", r.stderr)
        self.assertIn("no luck", r.stderr)
        for args, message in ((["nothing"], "no benchmark with 'nothing'"), (["a", "b"], "usage")):
            with self.subTest(args):
                r = self.bench(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn(message, r.stderr)

    def test_compares_with_the_release(self) -> None:
        bench = "def bench_{0}():\n    import demo\n    demo.{0}()\n"
        files = {
            "benchmarks/bench_demo.py": "".join(map(bench.format, ("same", "slower", "added"))),
            "src/demo.py": "def same(): pass\ndef slower(): pass\n",
        }
        p = Project(files)
        self.addCleanup(p.close)
        identity = ["-c", "user.name=T", "-c", "user.email=t@example.com"]
        for args in (
            ["init", "-q"],
            ["add", "-A"],
            [*identity, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "release"],
            ["update-ref", "refs/remotes/origin/release", "HEAD"],
        ):
            subprocess.run(["git", *args], cwd=p.dir, check=True)
        slow = "import time\ndef same(): pass\ndef slower(): time.sleep(0.2)\ndef added(): pass\n"
        p.write("src/demo.py", slow)

        r = self.run_in(p, "slower")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(?m)^slower +\d+ +\d+ +\+\d+ %  TOO SLOW \(limit \+15 %\)$")
        self.assertRegex(r.stdout, r"median of 10 runs each, taking turns; release is \w+")
        self.assertRegex(r.stdout, r"(?m)^slowest change: \+\d+ % \(slower\), too slow$")
        # Not in the release: timed, but nothing to compare with.
        r = self.run_in(p, "added")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, r"(?m)^added +\d+ +new$")

    def test_change_is_the_median_of_the_pairs(self) -> None:
        from bench import _change

        # A hiccup in the second pair, a busy computer during the third. The
        # medians alone would say three times as slow.
        self.assertAlmostEqual(_change([1.1, 3.0, 3.3], [1.0, 1.0, 3.0]), 0.1)
        self.assertEqual(_change([1.0], []), 0.0)
