"""pls push: git push, then wait for the CI like pls ci.

It does not ask: typing `push` says it all. But like `pls release` it refuses
without a terminal, so that no script or AI assistant pushes by accident.
"""

from __future__ import annotations

from ..config.model import Config
from ..ui.console import Ui
from ..ui.terminal import interactive
from ..util import git
from . import ci


def push(config: Config, ui: Ui, args: list[str]) -> int:
    if args:
        ui.error(f"pls push: takes no arguments (got {' '.join(args)}); use git push for more")
        return 2
    if not interactive():
        ui.error("pls push only runs from a terminal, by a person")
        return 1

    # Fails without an upstream branch: then git push says what to do.
    ahead = git.run(config.root, "rev-list", "--count", "@{upstream}..HEAD")
    if ahead.returncode == 0 and int(ahead.stdout) == 0:
        ui.note("nothing to push")
    else:
        # On the terminal, because git may ask for a passphrase. --quiet drops
        # the progress, errors and questions still show.
        code = git.run_live(config.root, "push", "--quiet")
        if code != 0:
            ui.error("pls push: git push failed")
            return code
        ui.line("pushed" + (f" {ahead.stdout.strip()} commit(s)" if ahead.returncode == 0 else ""))

    try:
        passed = ci.wait_and_show(config.root, ui)
    except ci.CiUnknownError as e:
        # The push itself has worked, so this is no failure.
        ui.warning(f"could not check the CI: {e}")
        return 0
    except ci.CiError as e:
        ui.error(f"pls push: {e}")
        return 1
    return 1 if passed is False else 0  # None: no CI, nothing to wait for
