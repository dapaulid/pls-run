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
        self.assertRegex(r.stdout, r"(?m)^quick +\d+ +\d+  Needs the setup\.$")
        self.assertNotIn("import", r.stdout)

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
