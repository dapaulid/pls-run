"""End-to-end tests: write a pls.yml into a temp dir and run pls on it.

Run with: uv run pytest -n 4 (or pls test)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from typing import ClassVar

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

from pls_run.config import commands
from pls_run.config.loader import load
from pls_run.config.model import ConfigError

# These switch colors on. Tests that want colors set them themselves, all others
# must see the same output in GitHub Actions as on our machines.
for name in ("FORCE_COLOR", "GITHUB_ACTIONS"):
    os.environ.pop(name, None)

# Date and time at the end of every summary line.
TIMESTAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"

# Commands in the tests use this Python, quoted so spaces in its path work.
PY = '"' + sys.executable.replace("\\", "/") + '"'


# --- Helpers ------------------------------------------------------------------


class Project:
    def __init__(self, files: str | dict[str, str]) -> None:
        """`files` by name, or just the text of pls.yml."""
        if isinstance(files, str):
            files = {"pls.yml": files}
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        for name, text in files.items():
            self.write(name, text)

    def write(self, name: str, text: str) -> None:
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(textwrap.dedent(text).replace("PY", PY))

    def pls(self, *args: str, **env_overrides: str) -> subprocess.CompletedProcess:
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1", **env_overrides)
        return subprocess.run(
            [sys.executable, "-m", "pls_run", *args],
            cwd=self.dir,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            # Never a console as stdin: in a terminal (python -m unittest,
            # pls -v test) clean-all would ask, invisibly, and wait forever.
            stdin=subprocess.DEVNULL,
        )

    def close(self) -> None:
        self.tmp.cleanup()


# --- Running tasks ------------------------------------------------------------


class SplitTest(unittest.TestCase):
    def test_split(self) -> None:
        self.assertEqual(commands.split("a  b\tc"), ["a", "b", "c"])
        self.assertEqual(commands.split("""a "b c" 'd "e"' """), ["a", "b c", 'd "e"'])
        self.assertEqual(commands.split(r"C:\tools\x.exe --p=a\b"), [r"C:\tools\x.exe", r"--p=a\b"])
        self.assertEqual(commands.split("a '' b"), ["a", "", "b"])
        self.assertEqual(commands.split('x"y z"w'), ["xy zw"])
        with self.assertRaises(commands.SplitError):
            commands.split("a 'b")


class PlsTest(unittest.TestCase):
    def project(self, files: str | dict[str, str]) -> Project:
        p = Project(files)
        self.addCleanup(p.close)
        return p

    def test_list(self) -> None:
        p = self.project("""
            tasks:
              build:
                desc: builds it
                run: 'PY -c pass'
            """)
        r = p.pls()
        self.assertEqual(r.returncode, 0)
        self.assertRegex(r.stdout, r"build +builds it")

    def test_success_is_quiet_and_args_pass_through(self) -> None:
        p = self.project("""
            tasks:
              echo:
                run: 'PY -c "import sys; print(sys.argv[1:])"'
            """)
        r = p.pls("echo", "--map", "7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--map", r.stdout)  # buffered, not shown
        self.assertRegex(r.stderr, rf"✓ echo succeeded \(took \S+ m?s, ended {TIMESTAMP}\)")
        with open(os.path.join(p.dir, ".pls", "logs", "echo.log"), encoding="utf-8") as f:
            self.assertIn("['--map', '7']", f.read())
        r = p.pls("-v", "echo", "-v")  # -v after the task belongs to the task
        self.assertIn("['-v']", r.stdout)

    def test_failure_shows_tail_and_exit_code(self) -> None:
        p = self.project("""
            tasks:
              bad:
                run: |
                  PY -c "print('step one')"
                  # a comment line
                  PY -c "import sys; [print('line', i) for i in range(80)]; sys.exit(3)"
                  PY -c "print('never')"
            """)
        r = p.pls("bad")
        self.assertEqual(r.returncode, 3)
        self.assertIn("line 79", r.stdout)
        self.assertNotIn("line 29\n", r.stdout)  # only the last 50 lines
        self.assertNotIn("step one", r.stdout)  # only the failing command
        self.assertIn("last 50 of 80 lines", r.stderr)
        self.assertRegex(r.stderr, rf"✗ bad FAILED \(after \S+ m?s, ended {TIMESTAMP}\)")
        with open(os.path.join(p.dir, ".pls", "logs", "bad.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("step one", log)
        self.assertNotIn("never", log)

    def test_live_output(self) -> None:
        p = self.project("""
            tasks:
              show:
                output: live
                run: 'PY -c "print(42)"'
            """)
        r = p.pls("show")
        self.assertEqual(r.stdout.strip(), "42")

    def test_stream_without_terminal_is_live(self) -> None:
        # Piped (as here): no status line, and no FORCE_COLOR forced on the
        # command, so no color codes end up in a file or pipe.
        p = self.project("""
            tasks:
              show:
                output: stream
                run: 'PY -c "import os; print(42, os.environ.get(''FORCE_COLOR''))"'
            """)
        r = p.pls("show")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "42 None")

    def test_stream_on_a_terminal(self) -> None:
        if sys.platform == "win32":  # not a decorator: ty understands this
            self.skipTest("needs a pseudo terminal (pty)")
        import pty

        p = self.project(
            {
                "pls.yml": "tasks: { show: { output: stream, run: 'PY show.py' } }\n",
                "show.py": """
                    import os
                    print("colors", os.environ.get("FORCE_COLOR"))
                    print("äö", end="")
                    """,
            }
        )
        env = dict(os.environ, PYTHONPATH=SRC)
        env.pop("FORCE_COLOR", None)
        env.pop("NO_COLOR", None)
        main, child = pty.openpty()
        proc = subprocess.Popen(
            [sys.executable, "-m", "pls_run", "show"],
            cwd=p.dir,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=child,
            stderr=child,
        )
        os.close(child)
        out = b""
        while True:
            try:
                data = os.read(main, 65536)
            except OSError:  # Linux: EIO once the other side is closed
                break
            if not data:
                break
            out += data
        os.close(main)
        self.assertEqual(proc.wait(), 0)
        text = out.decode("utf-8", errors="replace")
        self.assertIn("colors 1", text)  # FORCE_COLOR=1 for the command
        # The half line at the end is finished before the summary.
        self.assertRegex(text, r"äö\r?\n.*show succeeded")

    def test_deps_run_once_in_order(self) -> None:
        p = self.project("""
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
            """)
        r = p.pls("all")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(p.dir, "order.txt")) as f:
            self.assertEqual(f.read(), "ab")
        self.assertIn("✓ a", r.stderr)
        self.assertIn("✓ all succeeded", r.stderr)

    def test_include_and_override(self) -> None:
        p = self.project(
            {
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
            }
        )
        r = p.pls()
        self.assertRegex(r.stdout, r"hello +mine")
        self.assertRegex(r.stdout, r"clean +shared clean  \(shared/common.yml\)")

    def test_cache(self) -> None:
        p = self.project(
            {
                "pls.yml": """
                tasks:
                  build:
                    run: |
                      PY -c "import shutil; shutil.copy('in.txt', 'out.txt')"
                    sources: [in.txt]
                    outputs: [out.txt]
                """,
                "in.txt": "one",
            }
        )
        self.assertIn("succeeded", p.pls("build").stderr)
        self.assertRegex(p.pls("build").stderr, rf"✓ build is up to date \(checked {TIMESTAMP}\)")
        self.assertIn("succeeded", p.pls("-f", "build").stderr)
        os.remove(os.path.join(p.dir, "out.txt"))  # missing output: rebuild
        self.assertIn("succeeded", p.pls("build").stderr)
        time.sleep(0.05)
        p.write("in.txt", "two, and longer")  # changed source: rebuild
        self.assertIn("succeeded", p.pls("build").stderr)
        self.assertIn("up to date", p.pls("build").stderr)

    def test_command_not_found_when_live(self) -> None:
        # The message went only to the log, and live output shows no log.
        p = self.project("""
            tasks:
              a:
                output: live
                run: 'no-such-program-xyz'
            """)
        r = p.pls("a")
        self.assertEqual(r.returncode, 127)
        self.assertIn("command not found: no-such-program-xyz", r.stderr)

    def test_command_not_found(self) -> None:
        p = self.project({"pls.yml": "tasks:\n  x:\n    run: 'no-such-command-pls'\n"})
        r = p.pls("x")
        self.assertEqual(r.returncode, 127)
        self.assertIn("command not found: no-such-command-pls", r.stdout)

    def test_options(self) -> None:
        from pls_run import __version__

        p = self.project("tasks:\n  hi:\n    run: 'x'\n")
        for option in ("-V", "--version"):
            self.assertEqual(p.pls(option).stdout, f"pls {__version__}\n")
        for option in ("-h", "--help"):
            self.assertIn("usage: pls [options] [task [args...]]", p.pls(option).stdout)
        self.assertEqual(p.pls("-l").stdout, p.pls().stdout)
        r = p.pls("--bogus", "hi")
        self.assertEqual(r.returncode, 2)
        self.assertIn("unknown option --bogus", r.stderr)

    def test_shell_task_quotes_arguments(self) -> None:
        p = self.project("""
            tasks:
              show:
                shell: true
                output: live
                run: 'PY -c "import sys; print(sys.argv[1:])"'
            """)
        r = p.pls("show", "two words", "c")
        self.assertEqual(r.stdout.strip(), "['two words', 'c']", r.stderr)

    def test_interrupted(self) -> None:
        """Ctrl+C ends the command, and the task does not count as done."""
        for output in ("on-error", "live"):
            with self.subTest(output):
                self.interrupt(output)

    def interrupt(self, output: str) -> None:
        import contextlib
        import io
        from unittest import mock

        from pls_run.core.runner import INTERRUPTED, Runner
        from pls_run.ui.console import Ui

        p = self.project(f"""
            tasks:
              slow:
                output: {output}
                sources: [pls.yml]
                run: 'PY slow.py'
            """)
        # The file says that the output is written: only then comes the Ctrl+C.
        p.write(
            "slow.py",
            "import time\nprint('waiting for changes', flush=True)\n"
            "open('ready', 'w').close()\ntime.sleep(20)\n",
        )

        def status(*_: object) -> None:
            if output == "on-error" and os.path.exists(os.path.join(p.dir, "ready")):
                raise KeyboardInterrupt

        wait = subprocess.Popen.wait
        waiting_for: list[subprocess.Popen] = []

        def interrupted_wait(proc: subprocess.Popen, timeout: float | None = None) -> int:
            waiting_for.append(proc)
            if len(waiting_for) == 1:
                raise KeyboardInterrupt
            # The command ignores Ctrl+C. Do not wait the real 3 s for that.
            return wait(proc, None if timeout is None else 0.1)

        out = io.StringIO()
        runner = Runner(load(os.path.join(p.dir, "pls.yml")), Ui(out))
        with (
            mock.patch.object(subprocess.Popen, "wait", interrupted_wait),
            mock.patch.object(Ui, "status", status),
            contextlib.chdir(p.dir),
            contextlib.redirect_stdout(io.StringIO()) as shown,
        ):
            self.assertEqual(runner.run("slow", []), INTERRUPTED, output)
        self.assertIn("slow interrupted", out.getvalue())
        # What it printed last tells why it seemed to hang. Live shows it anyway.
        self.assertEqual(shown.getvalue(), "waiting for changes\n" if output == "on-error" else "")
        self.assertIsNotNone(waiting_for[0].poll(), "the command still runs")
        self.assertFalse(os.path.exists(os.path.join(p.dir, ".pls", "cache.json")))

    def test_unknown_task_suggests(self) -> None:
        p = self.project({"pls.yml": "tasks:\n  build:\n    run: 'x'\n"})
        r = p.pls("biuld")
        self.assertEqual(r.returncode, 2)
        self.assertIn("did you mean 'build'", r.stderr)


# --- Built-in tasks -----------------------------------------------------------


class BuiltinTest(unittest.TestCase):
    def project(self, files: str | dict[str, str]) -> Project:
        p = Project(files)
        self.addCleanup(p.close)
        return p

    def test_clean(self) -> None:
        p = self.project({"pls.yml": "tasks: {}\n", "build/sub/a.txt": "x", "keep.txt": "y"})
        os.chmod(os.path.join(p.dir, "build", "sub", "a.txt"), 0o444)  # read-only
        r = p.pls("clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(p.dir, "build")))
        self.assertTrue(os.path.exists(os.path.join(p.dir, "keep.txt")))
        self.assertIn("nothing to clean", p.pls("clean").stderr)

    def test_listed_last_and_overridable(self) -> None:
        p = self.project("""
            tasks:
              clean:
                desc: my own clean
                run: 'PY -c pass'
              zebra:
                run: 'PY -c pass'
            """)
        out = p.pls().stdout
        self.assertRegex(out, r"clean +my own clean\n")
        self.assertLess(out.index("zebra"), out.index("clean-all"))
        self.assertIn("(built-in)", out)

    def test_clean_all(self) -> None:
        p = self.project(
            {
                ".gitignore": "ignored.txt\nbuild/\n",
                "pls.yml": "tasks: {}\n",
                "ignored.txt": "x",
                "build/out": "x",
                "work.txt": "x",
            }
        )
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

    def test_clean_removes_read_only_files(self) -> None:
        # As git and npm leave them; Windows refuses to delete those at first.
        p = self.project({"pls.yml": "tasks: {}\n", "build/locked.txt": "x"})
        os.chmod(os.path.join(p.dir, "build", "locked.txt"), 0o444)
        r = p.pls("clean")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(os.path.join(p.dir, "build")))

    def test_clean_refuses_arguments(self) -> None:
        p = self.project({"pls.yml": "tasks: {}\n", "build/out": "x"})
        self.assertEqual(p.pls("clean", "src").returncode, 2)
        self.assertEqual(p.pls("clean-all", "-y", "src").returncode, 2)
        self.assertTrue(os.path.exists(os.path.join(p.dir, "build", "out")))

    def test_clean_all_asks_first(self) -> None:
        """Only a clear yes deletes anything."""
        import io
        from unittest import mock

        from pls_run.builtins.tasks import clean_all
        from pls_run.ui.console import Ui

        p = self.project(
            {"pls.yml": "tasks: {}\n", ".gitignore": "secret.env\n", "secret.env": "x"}
        )
        subprocess.run(["git", "init", "-q"], cwd=p.dir, check=True)
        config = load(os.path.join(p.dir, "pls.yml"))
        secret = os.path.join(p.dir, "secret.env")

        for answer in ("", "n", "yess", EOFError, KeyboardInterrupt, "Y"):
            out = io.StringIO()
            with (
                mock.patch("pls_run.builtins.tasks.interactive", return_value=True),
                mock.patch("builtins.input", side_effect=[answer]),
            ):
                code = clean_all(config, Ui(out), [])
            self.assertIn("secret.env", out.getvalue())  # shown before the question
            deleted = answer == "Y"
            self.assertEqual(code, 0 if deleted else 1, answer)
            self.assertEqual(os.path.exists(secret), not deleted, answer)

    def test_clean_all_without_git_removes_nothing(self) -> None:
        p = self.project({"pls.yml": "tasks: {}\n", ".gitignore": "a.txt\n", "a.txt": "x"})
        r = p.pls("clean-all", "-y")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a git repository", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(p.dir, "a.txt")))

    def test_without_pls_yml_only_init_works(self) -> None:
        p = self.project({})
        for args in [(), ("clean",)]:
            r = p.pls(*args)
            self.assertEqual(r.returncode, 2)
            self.assertIn(
                "no pls.yml here or in any parent directory (pls init creates one)", r.stderr
            )
        r = p.pls("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("created pls.yml with tasks: hello", r.stderr)
        r = p.pls("hello")  # the example runs, and its output shows
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "hello from pls")

    def test_init_finds_npm_scripts_and_python_tests(self) -> None:
        p = self.project(
            {
                "package.json": """
                    {"scripts": {
                        "build": "node b.mjs", "pretest": "x", "test": "vitest",
                        "postinstall": "y", "build:prod": "node b.mjs --prod's"
                    }}
                    """,
                "tests/test_a.py": "",
            }
        )
        r = p.pls("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        config = load(os.path.join(p.dir, "pls.yml"))
        own = [n for n, t in config.tasks.items() if t.origin == "pls.yml"]
        # npm's own test wins over the Python one; lifecycle and pre/post scripts are left out
        self.assertEqual(own, ["build", "test", "build:prod", "check"])
        self.assertEqual(config.tasks["build:prod"].commands, ["npm run build:prod"])
        self.assertEqual(config.tasks["build:prod"].desc, "node b.mjs --prod's")
        self.assertEqual(config.tasks["check"].deps, ["test"])

        p = self.project({"tests/test_a.py": ""})
        p.pls("init")
        config = load(os.path.join(p.dir, "pls.yml"))
        self.assertEqual(config.tasks["test"].commands, ["python -m unittest discover -s tests"])

    def test_init_never_overwrites(self) -> None:
        p = self.project({"pls.yml": "tasks:\n  mine:\n    run: 'PY -c pass'\n"})
        r = p.pls("init")
        self.assertEqual(r.returncode, 1)
        self.assertIn("pls.yml exists already, nothing changed", r.stderr)
        with open(os.path.join(p.dir, "pls.yml"), encoding="utf-8") as f:
            self.assertIn("mine", f.read())

    def test_init_and_release_refuse_arguments(self) -> None:
        p = self.project({"pls.yml": "tasks: {}\n"})
        for task in ("init", "release"):
            r = p.pls(task, "now")
            self.assertEqual(r.returncode, 2)
            self.assertIn(f"pls {task}: takes no arguments", r.stderr)

    def test_init_below_a_project(self) -> None:
        p = self.project({"pls.yml": "tasks:\n  mine:\n    run: 'PY -c pass'\n"})
        sub = os.path.join(p.dir, "sub")
        os.makedirs(sub)
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1")
        r = subprocess.run(
            [sys.executable, "-m", "pls_run", "init"],
            cwd=sub,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("note: ../pls.yml covered this directory so far", r.stderr)
        self.assertTrue(os.path.exists(os.path.join(sub, "pls.yml")))

    def test_install_plan(self) -> None:
        # -n only shows the commands; really installing would touch the machine.
        p = self.project(
            {
                "pls.yml": "tasks: {}\n",
                "package.json": '{"name": "x", "bin": {"x": "cli.js"}}',
                "pyproject.toml": '[project]\nname = "x"\n\n[project.scripts]\nx = "x:main"\n',
            }
        )
        r = p.pls("install", "-n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("$ npm install\n$ npm link\n$ uv tool install --editable .\n", r.stderr)

    def test_install_refuses_to_replace_itself(self) -> None:
        # Named like the environment this Python runs from, the project looks
        # like the tool pls itself runs from (see install._is_running_tool).
        name = os.path.basename(os.path.normpath(sys.prefix))
        p = self.project(
            {
                "pls.yml": "tasks: {}\n",
                "pyproject.toml": f"""
                    [project]
                    name = "{name}"

                    [project.scripts]
                    x = "x:main"
                    """,
            }
        )
        r = p.pls("install")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("pls cannot reinstall itself", r.stderr)
        self.assertIn("Run it yourself: uv tool install --editable .", r.stderr)
        self.assertNotIn("$ uv", r.stderr)

    def test_install_without_command(self) -> None:
        p = self.project(
            {
                "pls.yml": "tasks: {}\n",
                "package.json": '{"name": "x"}',
                "pyproject.toml": '[project]\nname = "x"\n',
            }
        )
        r = p.pls("install", "-n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("$ npm install", r.stderr)
        self.assertNotIn("npm link", r.stderr)
        self.assertNotIn("uv tool", r.stderr)
        self.assertIn("no [project.scripts]", r.stderr)

    def test_install_runs_the_steps_until_one_fails(self) -> None:
        import io
        from unittest import mock

        from pls_run.builtins.install import INTERRUPTED, install
        from pls_run.ui.console import Ui

        p = self.project({"pls.yml": "tasks: {}\n", "package.json": '{"name": "x", "bin": "x.js"}'})
        config = load(os.path.join(p.dir, "pls.yml"))
        done = subprocess.CompletedProcess([], 0)
        failed = subprocess.CompletedProcess([], 7)
        for results, code, calls in [
            ([done, done], 0, [["npm", "install"], ["npm", "link"]]),
            ([failed], 7, [["npm", "install"]]),
            ([KeyboardInterrupt], INTERRUPTED, [["npm", "install"]]),
        ]:
            with (
                mock.patch("pls_run.builtins.install.shutil.which", side_effect=str),
                mock.patch("pls_run.builtins.install.subprocess.run", side_effect=results) as run,
            ):
                self.assertEqual(install(config, Ui(io.StringIO()), []), code)
            self.assertEqual([c.args[0] for c in run.call_args_list], calls)

    def test_install_with_broken_project_files(self) -> None:
        from pls_run.builtins.install import plan

        p = self.project({"package.json": "{broken", "pyproject.toml": "[broken"})
        steps, notes, problems = plan(p.dir)
        # npm reports a broken package.json itself, pyproject.toml is ours to check.
        self.assertEqual((steps, notes), ([["npm", "install"]], []))
        self.assertIn("pyproject.toml cannot be read", problems[0])

    def test_install_stops_at_broken_pyproject(self) -> None:
        for content in (b"[broken", b'name = "\xff"'):  # not TOML, not UTF-8
            p = self.project({"pls.yml": "tasks: {}\n", "package.json": "{}"})
            with open(os.path.join(p.dir, "pyproject.toml"), "wb") as f:
                f.write(content)
            r = p.pls("install", "-n")
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertIn("pyproject.toml cannot be read, fix it first: ", r.stderr)
            self.assertNotIn("$ npm", r.stderr)  # nothing runs
            self.assertNotIn("Traceback", r.stderr)

    def test_install_nothing_or_missing_program(self) -> None:
        p = self.project({"pls.yml": "tasks: {}\n"})
        self.assertIn("nothing to install", p.pls("install").stderr)
        self.assertEqual(p.pls("install", "--now").returncode, 2)
        p.write("package.json", '{"name": "x"}')
        r = p.pls("install", PATH=p.dir)  # npm cannot be found
        self.assertEqual(r.returncode, 127)
        self.assertIn("npm not found; install Node.js", r.stderr)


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
        """Exit code, output and the requested paths, given GitHub's answers."""
        import io
        from unittest import mock

        from pls_run.builtins import ci
        from pls_run.ui.console import Ui

        out = io.StringIO()
        clock = iter(range(0, 100_000, 20))  # every look at the clock: 20 s later
        with (
            mock.patch.object(ci, "_get", side_effect=answers) as get,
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


class VersionTest(unittest.TestCase):
    def test_changelog_matches_version(self) -> None:
        """pls release tags the top heading of CHANGELOG.md; it must be the version we ship."""
        import re

        from pls_run import __version__

        root = os.path.dirname(SRC)
        with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
            top = re.findall(r"^## +(\S+)", f.read(), re.MULTILINE)[0]
        self.assertIn(top, ("Unreleased", __version__))


# --- Reading pls.yml ----------------------------------------------------------


class ConfigTest(unittest.TestCase):
    def check_error(self, text: str, expected: str) -> None:
        p = Project({"pls.yml": text})
        try:
            with self.assertRaises(ConfigError) as cm:
                load(os.path.join(p.dir, "pls.yml"))
            self.assertIn(expected, str(cm.exception))
        finally:
            p.close()

    def test_errors(self) -> None:
        self.check_error("tasks:\n  a:\n    rnu: 'x'\n", "did you mean 'run'")
        self.check_error("tasks:\n  a:\n    run: yes\n", "single quotes")
        self.check_error("tasks:\n  no:\n    run: 'x'\n", "is not text")
        self.check_error("tasks:\n  a:\n    run: 'x'\n  a:\n    run: 'y'\n", "duplicate key 'a'")
        self.check_error("tasks:\n  a:\n    deps: [b]\n", "unknown dependency 'b'")
        self.check_error("tasks:\n  a:\n    output: loud\n    run: 'x'\n", "output must be")
        self.check_error("tasks:\n  a:\n    run: 'x \"y'\n", "unclosed")
        self.check_error("tasks:\n  a:\n    desc: d\n", "needs run or deps")
        self.check_error("include: [pls.yml]\n", "include cycle")

    def test_more_errors(self) -> None:
        task = "tasks:\n  a:\n    run: 'x'\n"
        for text, expected in [
            ("tasks: [\n", "pls.yml: invalid YAML"),
            ("- a\n", "expected keys 'include' and 'tasks'"),
            ("tasks: [a]\n", "'tasks' must be a mapping"),
            ("include: [gone.yml]\n", "gone.yml: cannot read"),
            ("tasks:\n  a: 'x'\n", "expected keys like desc, run, deps"),
            ("tasks:\n  a:\n", "needs run or deps"),
            (task + "    shell: 1\n", "shell must be true or false"),
            (task + "    outputs: [o]\n", "outputs needs sources"),
            (task + "    sources: [1]\n", "expected a list of text"),
            (task + "    report: [a]\n", "report must be a mapping"),
            (task + "    report:\n      1: { match: 'x' }\n", "report name 1 is not text"),
        ]:
            with self.subTest(text):
                self.check_error(text, expected)

    def test_empty_values_are_fine(self) -> None:
        for text in ("", "tasks:\n", "tasks:\n  a:\n    run: 'x'\n    report:\n"):
            p = Project(text)
            self.addCleanup(p.close)
            load(os.path.join(p.dir, "pls.yml"))

    def test_report_errors(self) -> None:
        def report(entries: str, extra: str = "") -> str:
            return f"tasks:\n  a:\n    run: 'x'\n{extra}    report:\n{entries}"

        self.check_error(report("      t: { macth: 'x' }\n"), "did you mean 'match'")
        self.check_error(report("      t: { take: all }\n"), "needs match")
        self.check_error(report("      t: 'x'\n"), "expected { match")
        self.check_error(report("      t: { match: 'x', take: most }\n"), "take must be")
        self.check_error(report("      t: { match: 'x', min: low }\n"), "min must be a number")
        self.check_error(report("      t: { match: 'x', min: 5, max: 1 }\n"), "min is greater")
        self.check_error(
            report("      t: { match: 'x', tolerance: 1 }\n"), "tolerance needs equals"
        )
        self.check_error(report("      t: { match: 'x', equals: [1] }\n"), "text or a number")
        self.check_error(
            report("      t: { match: 'x', equals: 1, tolerance: -1 }\n"), "not be negative"
        )
        self.check_error(report("      t: { match: 'x', optional: 1 }\n"), "true or false")
        self.check_error(report("      t: { match: 'x', unit: 5 }\n"), "unit must be text")
        self.check_error(report("      t: { match: 'x', take: all, unit: s }\n"), "no effect")
        self.check_error(
            "tasks:\n  a:\n    deps: [b]\n    report:\n      t: { match: 'x' }\n"
            "  b:\n    run: 'x'\n",
            "report needs run",
        )
        self.check_error(
            report("      t: { match: 'x', take: all, optional: true }\n"), "no effect"
        )
        self.check_error(
            report(
                "      t: { match: 'x', equals: '${setpiont}' }\n      setpoint: { match: 'y' }\n"
            ),
            "unknown value '${setpiont}' (did you mean 'setpoint'?)",
        )
        self.check_error(
            report(
                "      t: { match: 'x', equals: '${n}' }\n      n: { match: 'y', take: count }\n"
            ),
            "another single value",
        )
        self.check_error(
            report("      t: { match: 'x' }\n", "    output: live\n"), "use output: stream"
        )

    def test_dependency_cycle(self) -> None:
        p = Project({"pls.yml": "tasks:\n  a:\n    deps: [b]\n  b:\n    deps: [a]\n"})
        try:
            r = p.pls("a")
            self.assertEqual(r.returncode, 2)
            self.assertIn("dependency cycle: a -> b -> a", r.stderr)
        finally:
            p.close()


# --- Up-to-date tasks and stored state ----------------------------------------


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


# --- Report -------------------------------------------------------------------


class ReportTest(unittest.TestCase):
    """Values from the output, with expectations (docs/design/report.md)."""

    # Prints 50 measurements; the interesting lines depend on the mode.
    FAKE = """
        import sys
        mode = sys.argv[1]
        print("Setpoint: 20.0")
        for i in range(50):
            print(f"measurement {i}: {i * 1.5}")
        # Colored, as with FORCE_COLOR: the report must see through it.
        print("\\x1b[32mTemperature: " + ("23.1" if mode == "bad" else "20.3") + "\\x1b[0m")
        if mode == "crash":
            sys.exit(3)
        if mode == "bad":
            print("ERROR sensor 3 timeout")
            print("ERROR sensor 7 timeout")
        else:
            print("Pressure: 1013")
        """

    # Indented to sit below `run:` of a task (see measure()).
    REPORT = (
        "  report:\n"
        "    setpoint:    { match: 'Setpoint: (\\S+)' }\n"
        "    temperature: { match: 'Temperature: (\\S+)', equals: '${setpoint}', tolerance: 0.5 }\n"
        "    pressure:    { match: 'Pressure: (\\S+)', min: 900, max: 1100 }\n"
        "    skipped:     { match: 'skipped (\\d+)', optional: true }\n"
        "    errors:      { match: '^ERROR (.*)', take: all, max: 0 }\n"
    )

    def project(self, tasks: str) -> Project:
        """tasks: the body of `tasks:`, at any indentation."""
        body = textwrap.indent(textwrap.dedent(tasks), "  ")
        p = Project({"fake.py": self.FAKE, "pls.yml": "tasks:\n" + body})
        self.addCleanup(p.close)
        return p

    def measure(self, mode: str, extra: str = "") -> Project:
        """A task `measure` running fake.py in the given mode, with REPORT."""
        return self.project(f"measure:\n  run: 'PY fake.py {mode}'\n{extra}" + self.REPORT)

    def last_line(self, r: subprocess.CompletedProcess) -> str:
        return r.stderr.rstrip("\n").splitlines()[-1]

    def test_all_expectations_met(self) -> None:
        p = self.measure("good")
        r = p.pls("measure")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("\nmeasure report\n" + "-" * 60, r.stderr.replace("─", "-"))
        self.assertIn("temperature  20.3\n", r.stderr)
        self.assertIn("pressure     1013\n", r.stderr)
        self.assertIn("skipped      —\n", r.stderr)
        self.assertIn("errors       0\n", r.stderr)
        self.assertRegex(self.last_line(r), "measure succeeded")
        self.assertEqual(r.stdout, "")  # on-error: the output stays hidden

    def test_missed_expectations_fail_without_output_tail(self) -> None:
        p = self.measure("bad")
        r = p.pls("measure")
        self.assertEqual(r.returncode, 1)
        self.assertIn("temperature  23.1  (expected 20.0 ± 0.5)\n", r.stderr)
        self.assertIn("pressure     N/A   (expected a value)\n", r.stderr)
        self.assertIn(
            "errors       2     (expected at most 0)\n  · sensor 3 timeout\n  · sensor 7 timeout\n",
            r.stderr,
        )
        self.assertRegex(self.last_line(r), r"^✗ measure FAILED \(after .*\)$")
        # The command worked: the report says what is wrong, no output tail.
        self.assertNotIn("measurement 49", r.stdout + r.stderr)

    def test_failed_command_shows_tail_and_does_not_judge_missing(self) -> None:
        p = self.measure("crash")
        r = p.pls("measure")
        self.assertEqual(r.returncode, 3)
        self.assertIn("measurement 49", r.stdout)  # the usual output tail
        self.assertIn("pressure     N/A\n", r.stderr)  # missing, but not judged
        self.assertNotIn("expected a value", r.stderr)
        self.assertRegex(self.last_line(r), "measure FAILED")

    def test_lists_are_cut_and_kept_for_up_to_date(self) -> None:
        p = self.project("""\
              measure:
                run: 'PY fake.py good'
                sources: [fake.py]
                report:
                  numbers: { match: '^measurement (\\d+)', take: all }
            """)
        first = p.pls("measure")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("numbers  50\n  · 0\n", first.stderr)
        self.assertIn("  · 19\n  … 30 more, see .pls/logs/measure.log\n", first.stderr)
        self.assertNotIn("· 20\n", first.stderr)
        again = p.pls("measure")
        self.assertRegex(self.last_line(again), "measure is up to date")

        def without_last_line(r: subprocess.CompletedProcess) -> str:
            return r.stderr[: r.stderr.rindex("\n", 0, len(r.stderr) - 1)]

        self.assertEqual(without_last_line(again), without_last_line(first))

    def test_several_tasks_in_one_block(self) -> None:
        p = self.project("""\
              a:
                run: 'PY fake.py good'
                report:
                  temperature: { match: 'Temperature: (\\S+)' }
                  pressure: { match: 'Pressure: (\\S+)' }
              b:
                run: 'PY fake.py good'
                report:
                  setpoint: { match: 'Setpoint: (\\S+)' }
              both:
                deps: [a, b]
            """)
        r = p.pls("both")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(
            "a  temperature  20.3\n   pressure     1013\nb  setpoint     20.0\n", r.stderr
        )
        self.assertEqual(r.stderr.count("report\n"), 1)
        self.assertIn("\nboth report\n", r.stderr)  # the task that was called

    def test_stream_and_verbose_still_read_the_output(self) -> None:
        p = self.measure("good", "  output: stream\n")
        for args in (["measure"], ["-v", "measure"]):
            r = p.pls(*args)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("measurement 49", r.stdout)  # shown as it happens
            self.assertIn("pressure     1013\n", r.stderr)

    def test_expectations_say_what_was_missed(self) -> None:
        from pls_run.core.report import evaluate

        for spec, value, expected in [
            ({"equals": "ok"}, "ok", None),
            ({"equals": "ok"}, "bad", "ok"),
            ({"equals": 5}, "5.0", None),
            ({"equals": 5}, "6", "5"),
            ({"min": 3}, "2", "at least 3"),
            ({"max": 3}, "4", "at most 3"),
            ({"min": 1, "max": 3}, "4", "1…3"),
            ({"min": 1}, "many", "at least 1"),  # not a number
        ]:
            with self.subTest(spec=spec, value=value):
                (row,) = evaluate({"v": {"match": "v=(.*)", **spec}}, f"v={value}", True, "x")
                self.assertEqual((row["ok"], row["expected"]), (expected is None, expected))

    def test_unit(self) -> None:
        p = self.project("""
            measure:
              run: 'PY fake.py bad'
              report:
                temperature: { match: 'Temperature: (\\S+)', unit: '%', max: 20 }
                setpoint: { match: 'Setpoint: (\\S+)', unit: s }
                pressure: { match: 'Pressure: (\\S+)', unit: hPa }
            """)
        r = p.pls("measure")
        self.assertIn("temperature  23.1%   (expected at most 20%)\n", r.stderr)
        self.assertIn("setpoint     20.0 s\n", r.stderr)
        self.assertIn("pressure     N/A     (expected a value)\n", r.stderr)

    def test_invalid_pattern_found_when_run(self) -> None:
        p = self.project("measure:\n  run: 'PY fake.py good'\n  report:\n    t: { match: '(x' }\n")
        r = p.pls("measure")
        self.assertEqual(r.returncode, 2)
        self.assertIn("report 't': match: missing )", r.stderr)


# --- Run times and status line ------------------------------------------------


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


# --- Cache of parsed files ----------------------------------------------------


class ConfigCacheTest(unittest.TestCase):
    """The parsed pls.yml is kept in .pls/config.json (see config/parse_cache.py)."""

    FILES: ClassVar = {
        # zeta before alpha: the cache must keep the order, not sort it
        "pls.yml": """
            include: [shared/common.yml]
            tasks:
              zeta:
                desc: last letter
                run: 'PY -c pass'
              alpha:
                desc: first letter
                deps: [zeta]
            """,
        "shared/common.yml": """
            tasks:
              common:
                desc: shared one
                run: 'PY -c pass'
            """,
    }

    def setUp(self) -> None:
        self.p = Project(self.FILES)
        self.addCleanup(self.p.close)
        self.cache_file = os.path.join(self.p.dir, ".pls", "config.json")

    # Slow to import, kept off the start path (docs/decisions.md, Config cache).
    HEAVY = ("yaml", "dataclasses", "inspect", "typing")

    def list_tasks(self) -> tuple[str, bool]:
        """Lists the tasks in a fresh process; returns output and whether yaml was imported.

        Also checks that no other heavy module was imported.
        """
        code = (
            "import sys; from pls_run.cli import main; main([]); "
            f"print('heavy:', *[m for m in {self.HEAVY!r} if m in sys.modules])"
        )
        env = dict(os.environ, PYTHONPATH=SRC, NO_COLOR="1")
        # Not measured by pls coverage: coverage itself imports typing and inspect.
        env.pop("COVERAGE_PROCESS_CONFIG", None)
        env.pop("COVERAGE_PROCESS_START", None)
        r = subprocess.run(
            [sys.executable, "-c", code],
            cwd=self.p.dir,
            env=env,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        out, heavy = r.stdout.rsplit("heavy:", 1)
        loaded = set(heavy.split())
        self.assertEqual(loaded - {"yaml"}, set(), "imported on every start")
        return out, "yaml" in loaded

    def read_cache(self) -> str:
        with open(self.cache_file, encoding="utf-8") as f:
            return f.read()

    def test_hit_skips_yaml_and_gives_the_same(self) -> None:
        first, parsed = self.list_tasks()
        self.assertTrue(parsed)
        self.assertTrue(os.path.isfile(self.cache_file))
        second, parsed = self.list_tasks()
        self.assertFalse(parsed)
        self.assertEqual(first, second)
        self.assertRegex(second, r"(?s)common.*zeta.*alpha")  # includes come first
        self.assertEqual(
            [f for f in os.listdir(os.path.dirname(self.cache_file)) if f.endswith(".tmp")],
            [],
        )

    def test_change_in_included_file_is_seen(self) -> None:
        self.list_tasks()
        self.p.write(
            "shared/common.yml",
            """
            tasks:
              common:
                desc: changed and longer
                run: 'PY -c pass'
            """,
        )
        out, parsed = self.list_tasks()
        self.assertTrue(parsed)
        self.assertIn("changed and longer", out)
        self.assertFalse(self.list_tasks()[1])

    def test_errors_are_not_cached(self) -> None:
        self.list_tasks()
        before = self.read_cache()
        self.p.write("pls.yml", "tasks:\n  no:\n    run: 'x'\n")
        for _ in range(2):  # the same message every time, from real parsing
            r = self.p.pls()
            self.assertEqual(r.returncode, 2)
            self.assertIn("is not text", r.stderr)
        self.assertEqual(self.read_cache(), before)

    def test_broken_or_old_cache_is_ignored(self) -> None:
        self.list_tasks()
        for text in ("not json {", '{"format": 0, "files": {}}', "[]"):
            with open(self.cache_file, "w", encoding="utf-8") as f:
                f.write(text)
            out, parsed = self.list_tasks()
            self.assertTrue(parsed)
            self.assertIn("first letter", out)


if __name__ == "__main__":
    unittest.main()
