"""Running tasks: order, arguments, output, failures."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest

from project import SRC, TIMESTAMP, Project

from pls_run.config import commands
from pls_run.config.loader import load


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

    def test_summary_on_error(self) -> None:
        p = self.project("""
            tasks:
              show:
                output: live
                summary: on-error
                run: 'PY -c "import sys; print(sys.argv[1]); sys.exit(int(sys.argv[1]))"'
            """)
        r = p.pls("show", "0")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "0\n", ""))
        r = p.pls("show", "3")
        self.assertEqual(r.returncode, 3)
        self.assertIn("show FAILED", r.stderr)

    def test_summary_on_error_counts_only_for_the_called_task(self) -> None:
        p = self.project("""
            tasks:
              quiet:
                summary: on-error
                run: 'PY -c "pass"'
              all:
                deps: [quiet]
                run: 'PY -c "pass"'
            """)
        self.assertEqual(p.pls("quiet").stderr, "")
        self.assertIn("all succeeded", p.pls("all").stderr)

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
