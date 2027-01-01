"""pls nice COMMAND and pls --nice TASK: low priority and a time limit."""

from __future__ import annotations

import os
import sys
import time
import unittest

from project import TIMESTAMP, Project

from pls_run.core import nice

# Prints its own priority: the class on Windows, the nice value elsewhere.
PRIORITY = """
import os, sys
if sys.platform == "win32":
    import ctypes
    kernel = ctypes.windll.kernel32
    print(kernel.GetPriorityClass(ctypes.c_void_p(-1)) == 0x4000)
else:
    print(os.nice(0) >= 10)
"""

# Starts a process that writes the time again and again, and then hangs (or, as
# an orphan, leaves the process alone).
PARENT = """
import subprocess, sys, time
subprocess.Popen([sys.executable, "child.py"])
print("waiting", flush=True)
if "--orphan" not in sys.argv:
    time.sleep(30)
"""
CHILD = """
import time
for _ in range(300):
    with open("alive", "w") as f:
        f.write(str(time.time()))
    time.sleep(0.1)
"""
GRANDPARENT = """
import subprocess, sys, time
subprocess.run([sys.executable, "parent.py", "--orphan"])
time.sleep(30)
"""

TASKS = """
    tasks:
      priority:
        output: live
        run: 'PY priority.py'
      slow:
        run: 'PY parent.py'
      slow-live:
        output: live
        run: 'PY parent.py'
      orphan:
        run: 'PY grandparent.py'
      all:
        deps: [priority, slow]
      fail:
        run: 'PY -c "raise SystemExit(3)"'
    """


class NiceTest(unittest.TestCase):
    def project(self, tasks: str | None = TASKS) -> Project:
        files = {
            "priority.py": PRIORITY,
            "parent.py": PARENT,
            "child.py": CHILD,
            "grandparent.py": GRANDPARENT,
        }
        p = Project(files | ({"pls.yml": tasks} if tasks else {}))
        self.addCleanup(p.close)
        return p

    def assert_child_ended(self, p: Project) -> None:
        alive = os.path.join(p.dir, "alive")
        self.assertTrue(os.path.exists(alive), "the child never started")
        with open(alive, encoding="utf-8") as f:
            before = f.read()
        time.sleep(0.5)
        with open(alive, encoding="utf-8") as f:
            self.assertEqual(f.read(), before, "the child still runs")

    def test_command(self) -> None:
        for tasks in (TASKS, None):  # also outside of a project
            with self.subTest(project=bool(tasks)):
                p = self.project(tasks)
                r = p.pls("nice", sys.executable, "priority.py")
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "True\n", ""))
                self.assertTrue(tasks or not os.path.exists(os.path.join(p.dir, ".pls")))

    def test_command_runs_in_the_current_folder_with_its_arguments(self) -> None:
        p = self.project()
        p.write("sub/file.txt", "")
        p.dir = os.path.join(p.dir, "sub")  # not where pls.yml is, as for tasks
        code = "import os, sys; print(os.path.basename(os.getcwd()), sys.argv[1:])"
        r = p.pls("nice", sys.executable, "-c", code, "--limit", "two words")
        self.assertEqual(r.stdout, "sub ['--limit', 'two words']\n", r.stderr)

    def test_command_fails(self) -> None:
        r = self.project().pls("nice", sys.executable, "-c", "raise SystemExit(3)")
        self.assertEqual(r.returncode, 3)
        self.assertIn("nice FAILED", r.stderr)

    # One test for each case rather than subtests: so they run in parallel.

    def test_command_times_out(self) -> None:
        self.time_out_command(TASKS)

    def test_command_times_out_without_a_project(self) -> None:
        self.time_out_command(None)

    def time_out_command(self, tasks: str | None) -> None:
        p = self.project(tasks)
        start = time.monotonic()
        r = p.pls("nice", "--limit", "2s", sys.executable, "parent.py")
        self.assertLess(time.monotonic() - start, 15)
        self.assertEqual(r.returncode, 124, r.stderr)
        self.assertEqual(r.stdout, "waiting\n")
        self.assertRegex(
            r.stderr,
            rf"^⚠︎ nice timed out at the limit of 2 s \(ended {TIMESTAMP}\)\n"
            r"  longer: pls nice --limit 5m \.\.\.\n$",
        )
        self.assert_child_ended(p)

    def test_task(self) -> None:
        r = self.project().pls("--nice", "priority")
        self.assertEqual((r.returncode, r.stdout), (0, "True\n"))
        self.assertIn("priority succeeded", r.stderr)
        self.assertEqual(self.project().pls("--nice", "fail").returncode, 3)

    def test_task_times_out_with_deps(self) -> None:
        self.time_out_task("all")

    def test_live_task_times_out(self) -> None:
        self.time_out_task("slow-live")

    def test_process_without_parent_is_ended(self) -> None:
        self.time_out_task("orphan")

    def time_out_task(self, name: str) -> None:
        p = self.project()
        r = p.pls("--nice", "--limit", "2s", name)
        self.assertEqual(r.returncode, 124, r.stderr)
        self.assertIn("waiting", r.stdout)  # the last output, as after Ctrl+C
        self.assertIn("nice timed out at the limit of 2 s", r.stderr)
        self.assertIn(f"longer: pls --nice --limit 5m {name}\n", r.stderr)
        self.assertNotIn("FAILED", r.stderr)
        self.assertNotIn("interrupted", r.stderr)
        self.assert_child_ended(p)

    def test_wrong_use(self) -> None:
        p = self.project()
        for args, message in [
            (("nice",), "no command"),
            (("nice", "--fast", "x"), "unknown option --fast"),
            (("nice", "slow"), "'slow' is a task (run it with: pls --nice slow)"),
            (("nice", "--limit", "5", "x"), "like 90s or 5m (got '5')"),
            (("nice", "--limit"), "like 90s or 5m (got '')"),
            (("--nice", "--limit", "0m", "slow"), "like 90s or 5m (got '0m')"),
            (("--limit", "5m", "slow"), "--limit only works together with --nice"),
        ]:
            with self.subTest(args):
                r = p.pls(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn(message, r.stderr)
        r = p.pls("nice", "no-such-program")
        self.assertEqual(r.returncode, 127)
        self.assertIn("command not found: no-such-program", r.stderr)

    def test_limits(self) -> None:
        self.assertEqual(nice.parse_limit("90s"), 90)
        self.assertEqual(nice.parse_limit("5m"), 300)
        self.assertEqual([nice.shown(s) for s in (60, 90, 300)], ["1 min", "90 s", "5 min"])
        self.assertEqual([nice.longer(s) for s in (60, 600)], ["5m", "20m"])
