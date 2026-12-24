"""Built-in tasks: clean, clean-all, init, install; the version."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from project import SRC, Project

from pls_run.config.loader import load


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


class VersionTest(unittest.TestCase):
    def test_changelog_matches_version(self) -> None:
        """pls release tags the top heading of CHANGELOG.md; it must be the version we ship."""
        import re

        from pls_run import __version__

        root = os.path.dirname(SRC)
        with open(os.path.join(root, "CHANGELOG.md"), encoding="utf-8") as f:
            top = re.findall(r"^## +(\S+)", f.read(), re.MULTILINE)[0]
        self.assertIn(top, ("Unreleased", __version__))
