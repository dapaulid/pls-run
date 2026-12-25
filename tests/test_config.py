"""Reading pls.yml: errors, includes, the cache of parsed files."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from typing import ClassVar

from project import SRC, Project

from pls_run.config.loader import load
from pls_run.config.model import ConfigError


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
        self.check_error("tasks:\n  a:\n    summary: never\n    run: 'x'\n", "summary must be")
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
