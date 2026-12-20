"""End-to-end tests: write a pls.yml into a temp dir and run pls on it.

Run with: python -m unittest discover -s tests
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

from pls_run import commands  # noqa: E402
from pls_run.config import ConfigError, load  # noqa: E402

# Commands in the tests use this Python, quoted so spaces in its path work.
PY = '"' + sys.executable.replace("\\", "/") + '"'


class Project:
    def __init__(self, files: dict[str, str]):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for name, text in files.items():
            self.write(name, text)

    def write(self, name: str, text: str):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).replace("PY", PY))

    def pls(self, *args: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1")
        return subprocess.run(
            [sys.executable, "-m", "pls_run", *args], cwd=self.dir, env=env,
            capture_output=True, text=True, encoding="utf-8",
        )

    def close(self):
        self.tmp.cleanup()


class SplitTest(unittest.TestCase):
    def test_split(self):
        self.assertEqual(commands.split("a  b\tc"), ["a", "b", "c"])
        self.assertEqual(commands.split('''a "b c" 'd "e"' '''), ["a", "b c", 'd "e"'])
        self.assertEqual(commands.split(r"C:\tools\x.exe --p=a\b"), [r"C:\tools\x.exe", r"--p=a\b"])
        self.assertEqual(commands.split("a '' b"), ["a", "", "b"])
        self.assertEqual(commands.split('x"y z"w'), ["xy zw"])
        with self.assertRaises(commands.SplitError):
            commands.split("a 'b")


class PlsTest(unittest.TestCase):
    def project(self, files: dict[str, str]) -> Project:
        p = Project(files)
        self.addCleanup(p.close)
        return p

    def test_list(self):
        p = self.project({"pls.yml": """
            tasks:
              build:
                desc: builds it
                run: 'PY -c pass'
            """})
        r = p.pls()
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout, r"build +builds it")

    def test_success_is_quiet_and_args_pass_through(self):
        p = self.project({"pls.yml": """
            tasks:
              echo:
                run: 'PY -c "import sys; print(sys.argv[1:])"'
            """})
        r = p.pls("echo", "--map", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--map", r.stdout)  # buffered, not shown
        self.assertIn("✓ echo succeeded", r.stderr)
        with open(os.path.join(p.dir, ".pls", "logs", "echo.log"), encoding="utf-8") as f:
            self.assertIn("['--map', '7']", f.read())
        r = p.pls("-v", "echo", "-v")  # -v after the task belongs to the task
        self.assertIn("['-v']", r.stdout)

    def test_failure_shows_tail_and_exit_code(self):
        p = self.project({"pls.yml": """
            tasks:
              bad:
                run: |
                  PY -c "print('step one')"
                  # a comment line
                  PY -c "import sys; [print('line', i) for i in range(80)]; sys.exit(3)"
                  PY -c "print('never')"
            """})
        r = p.pls("bad")
        self.assertEqual(r.returncode, 3)
        self.assertIn("line 79", r.stdout)
        self.assertNotIn("line 29\n", r.stdout)  # only the last 50 lines
        self.assertNotIn("step one", r.stdout)  # only the failing command
        self.assertIn("last 50 of 80 lines", r.stderr)
        self.assertIn("✗ bad FAILED", r.stderr)
        with open(os.path.join(p.dir, ".pls", "logs", "bad.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("step one", log)
        self.assertNotIn("never", log)

    def test_live_output(self):
        p = self.project({"pls.yml": """
            tasks:
              show:
                output: live
                run: 'PY -c "print(42)"'
            """})
        r = p.pls("show")
        self.assertEqual(r.stdout.strip(), "42")

    def test_deps_run_once_in_order(self):
        p = self.project({"pls.yml": """
            tasks:
              a:
                run: |
                  PY -c "open('order.txt', 'a').write('a')"
              b:
                deps: [a]
                run: |
                  PY -c "open('order.txt', 'a').write('b')"
              all:
                deps: [a, b]
            """})
        r = p.pls("all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(p.dir, "order.txt")) as f:
            self.assertEqual(f.read(), "ab")
        self.assertIn("✓ a", r.stderr)
        self.assertIn("✓ all succeeded", r.stderr)

    def test_include_and_override(self):
        p = self.project({
            "pls.yml": """
                include: [shared/common.yml]
                tasks:
                  hello:
                    desc: mine
                    run: 'PY -c pass'
                """,
            "shared/common.yml": """
                tasks:
                  hello:
                    desc: theirs
                    run: 'PY -c pass'
                  clean:
                    desc: shared clean
                    run: 'PY -c pass'
                """,
        })
        r = p.pls()
        self.assertRegex(r.stdout, r"hello +mine")
        self.assertRegex(r.stdout, r"clean +shared clean  \(shared/common.yml\)")

    def test_cache(self):
        p = self.project({
            "pls.yml": """
                tasks:
                  build:
                    run: |
                      PY -c "import shutil; shutil.copy('in.txt', 'out.txt')"
                    sources: [in.txt]
                    outputs: [out.txt]
                """,
            "in.txt": "one",
        })
        self.assertIn("succeeded", p.pls("build").stderr)
        self.assertIn("up to date", p.pls("build").stderr)
        self.assertIn("succeeded", p.pls("-f", "build").stderr)
        os.remove(os.path.join(p.dir, "out.txt"))  # missing output: rebuild
        self.assertIn("succeeded", p.pls("build").stderr)
        time.sleep(0.05)
        p.write("in.txt", "two, and longer")  # changed source: rebuild
        self.assertIn("succeeded", p.pls("build").stderr)
        self.assertIn("up to date", p.pls("build").stderr)

    def test_command_not_found(self):
        p = self.project({"pls.yml": "tasks:\n  x:\n    run: 'no-such-command-pls'\n"})
        r = p.pls("x")
        self.assertEqual(r.returncode, 127)
        self.assertIn("command not found: no-such-command-pls", r.stdout)

    def test_unknown_task_suggests(self):
        p = self.project({"pls.yml": "tasks:\n  build:\n    run: 'x'\n"})
        r = p.pls("biuld")
        self.assertEqual(r.returncode, 2)
        self.assertIn("did you mean 'build'", r.stderr)


class BuiltinTest(unittest.TestCase):
    def project(self, files: dict[str, str]) -> Project:
        p = Project(files)
        self.addCleanup(p.close)
        return p

    def test_clean(self):
        p = self.project({"pls.yml": "tasks: {}\n", "build/sub/a.txt": "x", "keep.txt": "y"})
        os.chmod(os.path.join(p.dir, "build", "sub", "a.txt"), 0o444)  # read-only
        r = p.pls("clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(p.dir, "build")))
        self.assertTrue(os.path.exists(os.path.join(p.dir, "keep.txt")))
        self.assertIn("nothing to clean", p.pls("clean").stderr)

    def test_listed_last_and_overridable(self):
        p = self.project({"pls.yml": """
            tasks:
              clean:
                desc: my own clean
                run: 'PY -c pass'
              zebra:
                run: 'PY -c pass'
            """})
        out = p.pls().stdout
        self.assertRegex(out, r"clean +my own clean\n")
        self.assertLess(out.index("zebra"), out.index("clean-all"))
        self.assertIn("(built-in)", out)

    def test_clean_all(self):
        p = self.project({
            ".gitignore": "ignored.txt\nbuild/\n",
            "pls.yml": "tasks: {}\n", "ignored.txt": "x", "build/out": "x", "work.txt": "x",
        })
        git = ["git", "-c", "init.defaultBranch=main"]
        subprocess.run([*git, "init", "-q"], cwd=p.dir, check=True)
        r = p.pls("clean-all")  # no terminal: refuses without -y
        self.assertEqual(r.returncode, 1)
        self.assertIn("ignored.txt", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(p.dir, "ignored.txt")))
        r = p.pls("clean-all", "-y")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(p.dir, "ignored.txt")))
        self.assertFalse(os.path.exists(os.path.join(p.dir, "build")))
        self.assertTrue(os.path.exists(os.path.join(p.dir, "work.txt")))  # untracked, not ignored
        self.assertFalse(os.path.exists(os.path.join(p.dir, ".pls")))
        self.assertIn("nothing to remove", p.pls("clean-all").stderr)


class ConfigTest(unittest.TestCase):
    def check_error(self, text: str, expected: str):
        p = Project({"pls.yml": text})
        try:
            with self.assertRaises(ConfigError) as cm:
                load(os.path.join(p.dir, "pls.yml"))
            self.assertIn(expected, str(cm.exception))
        finally:
            p.close()

    def test_errors(self):
        self.check_error("tasks:\n  a:\n    rnu: 'x'\n", "did you mean 'run'")
        self.check_error("tasks:\n  a:\n    run: yes\n", "single quotes")
        self.check_error("tasks:\n  no:\n    run: 'x'\n", "is not text")
        self.check_error("tasks:\n  a:\n    run: 'x'\n  a:\n    run: 'y'\n", "duplicate key 'a'")
        self.check_error("tasks:\n  a:\n    deps: [b]\n", "unknown dependency 'b'")
        self.check_error("tasks:\n  a:\n    output: loud\n    run: 'x'\n", "output must be")
        self.check_error("tasks:\n  a:\n    run: 'x \"y'\n", "unclosed")
        self.check_error("tasks:\n  a:\n    desc: d\n", "needs run or deps")
        self.check_error("include: [pls.yml]\n", "include cycle")

    def test_dependency_cycle(self):
        p = Project({"pls.yml": "tasks:\n  a:\n    deps: [b]\n  b:\n    deps: [a]\n"})
        try:
            r = p.pls("a")
            self.assertEqual(r.returncode, 2)
            self.assertIn("dependency cycle: a -> b -> a", r.stderr)
        finally:
            p.close()


if __name__ == "__main__":
    unittest.main()
