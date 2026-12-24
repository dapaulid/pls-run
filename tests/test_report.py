"""Values from the output and their expectations."""

from __future__ import annotations

import subprocess
import textwrap
import unittest

from project import Project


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
