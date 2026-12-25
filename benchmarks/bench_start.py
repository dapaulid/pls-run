"""The start of pls: what every command pays before anything runs."""

from __future__ import annotations

import os

PLS_YML = """\
tasks:
  build:
    desc: up to date after the first run
    run: git --version
    sources: [input.txt]
  check:
    desc: everything
    deps: [build]
"""


def setup() -> None:
    """A small project, with .pls/ filled by a first run."""
    from pls_run.cli import main

    with open("pls.yml", "w", encoding="utf-8") as f:
        f.write(PLS_YML)
    with open("input.txt", "w", encoding="utf-8") as f:
        f.write("unchanged\n")
    assert main(["build"]) == 0


def bench_list() -> None:
    """The list of tasks, pls.yml unchanged."""
    from pls_run.cli import main

    assert main([]) == 0


def bench_list_new_yml() -> None:
    """The list of tasks when pls.yml has to be parsed."""
    os.remove(".pls/config.json")
    from pls_run.cli import main

    assert main([]) == 0


def bench_up_to_date() -> None:
    """A task that has nothing to do."""
    from pls_run.cli import main

    assert main(["build"]) == 0
