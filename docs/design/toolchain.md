# Python toolchain: format, lint, typecheck, test, coverage, CI

Status: built 22.12.2026 (Dani and Claude), all seven steps. pls-run is the pilot for all our Python projects.

## Why

Change code without fear that something breaks or the quality drops. Before this there were 52 good end-to-end tests, but nothing checked format, lint rules or types, coverage was unknown, and no CI ran the tests on Linux although pls must behave the same there.

## Decisions

| Task | Tool |
|---|---|
| Environment, versions | uv, `uv.lock` committed |
| Format, lint | ruff: default rules plus `I` (import order), `ANN` (annotations required) and `E501` (line length: the formatter leaves long strings and comments alone) |
| Typecheck | ty, once for Windows and once for Linux |
| Test | pytest with pytest-xdist; the unittest tests stay as they are |
| Coverage | coverage.py through pytest-cov |
| CI | GitHub Actions on Windows and Linux, with Python 3.11 and the newest version |

* All tools are development dependencies (`[dependency-groups]`). Users of pls still get only PyYAML.
* First by hand in `pls.yml`. Building the tasks into pls comes later, with the second Python project, when we know what is really common.
* Rejected: shipping the tools with pls. A pls update could break the checks of every project at once (their CI installs pls from the `release` branch), old commits would be checked with new tools, and pytest and ty need the project's own environment anyway.
* ty instead of mypy: both found the same problems once the code was annotated; ty is faster and comes from the makers of uv and ruff.

## Tasks

As planned; the current ones are in `pls.yml`.

```yaml
tasks:
  format:
    desc: format the code and apply safe lint fixes
    run: |
      uv run ruff check --fix .
      uv run ruff format .

  lint:
    desc: format and lint rules, changes nothing
    run: |
      uv run ruff format --check .
      uv run ruff check .

  typecheck:
    desc: types, for Windows and Linux
    run: |
      uv run ty check --python-platform win32
      uv run ty check --python-platform linux

  test:
    desc: all tests, in parallel
    run: 'uv run pytest -n 4'

  coverage:
    desc: all tests with coverage, fails below the minimum
    run: 'uv run pytest -n 4 --cov'

  check:
    desc: everything that must pass before a commit or release
    deps: [lint, typecheck, test]
```

`coverage` is not part of `check`, because it takes about twice as long as `test`. CI runs it once per system, with the newest Python. `pls release` runs `check`, so a release gets lint and types for free.

## Measured before (22.12.2026, Dani's Windows machine, in a copy)

| What | Result |
|---|---|
| Tests one after the other / `-n 4` / `-n auto` | 17.0 s / 6.3 s / 8.0 s |
| Tests with coverage, `-n 4` | 15 s |
| Coverage, with branches | 89 %, lowest `cli.py` 80 %, `builtins.py` 82 %, `release.py` and `state.py` 83 % |
| ruff, default rules | 20 findings in `src` and `tests` |
| ruff, missing annotations (`ANN`) | 89 in `src`, 65 in `tests` |
| ty | 4 findings, 2 in `src` and 2 in `tests` |
| Files that `ruff format` changes, at 88 / 100 / 120 columns | 12 / 11 / 10 of 16 |

## Result

| What | Before | After |
|---|---|---|
| All tests | 17 s (52 tests) | about 7 to 9 s (62 tests) |
| `pls check` | tests only | lint 0.2 s, types 0.3 s, tests |
| Coverage | 89 % | 91 % on Windows, 90.5 % on Linux |
| Startup (median of 40) | 95.3 ms | 96.3 ms, close to the noise |

What it found: one bug in pls (`clean-all` on Linux, by running there at all), three tests that only worked on our machines. ruff and ty found no bug, but assumptions that were written nowhere. Three bugs seeded on purpose that ty and mypy had missed before are caught since everything is annotated, and the new tests caught all five bugs seeded to check them.

## Known traps

* **Coverage breaks the 4 tests in `ConfigCacheTest`** that check that `typing` and `inspect` are not imported at startup: coverage itself imports them in the child process. Fix, tried in the copy: `list_tasks()` removes `COVERAGE_PROCESS_CONFIG` and `COVERAGE_PROCESS_START` from the environment of its child, so that this process is not measured. All tests pass then, coverage stays at 89 %.
* **Annotations must not import `typing` at startup** (see `CLAUDE.md`). All files have `from __future__ import annotations`, so names used only in annotations can be imported in an `if TYPE_CHECKING:` block, with `TYPE_CHECKING = False` defined in the module instead of imported. Tried with ty 1.5.0: it resolves these types.
* **ty calls Windows `win32`.** It accepts `windows` without complaint, but then checks differently.
* **In CI, pls cannot replace itself while it runs** (Windows): start it as `python -m pls_run`, not as `pls`.
* **pls switches colors on in GitHub Actions** (`GITHUB_ACTIONS`). The tests remove that variable (and `FORCE_COLOR`), so that they see the same output everywhere.
* **On GitHub's Windows machines the temp folder is on `C:`, the checkout on `D:`.** There is no relative path between drives. Tests that call pls code in their own process must change into the project first (`contextlib.chdir`), as a real call would be.
* **Tests need git 2.28 or newer** (`git init -b`). With git 2.25 (Ubuntu 20.04) the four `ReleaseTest` tests that create a repo fail.
* **Found by running on Linux** (WSL, 22.12.2026): `pls clean-all` relied on git not listing `.pls/`, which is only true on Windows. Fixed.

## Steps

One commit each, `pls check` green after every one. CI comes before the large changes, so that it guards them.

| # | Commit | What |
|---|---|---|
| 1 | `chore: manage the dev environment with uv` | `dev` group, `uv.lock`, `test` runs pytest in parallel |
| 2 | `ci: test on Windows and Linux` | workflow with Python 3.11 and newest; fix what Linux finds |
| 3 | `style: format with ruff` | the one-time conversion of the old code, hash into `.git-blame-ignore-revs` afterwards. Later formatting goes into the normal commits |
| 4 | `chore: lint with ruff` | tasks `format` and `lint`, fix the 20 findings and the import order |
| 5 | `refactor: annotate everything, check types with ty` | `ANN` and task `typecheck`, startup time measured before and after |
| 6 | `test: measure coverage` | task `coverage`, minimum 90 %; needed more tests (89 % before); written for what can do damage: `clean-all` and `release` |
| 7 | `docs: describe the toolchain` | `CLAUDE.md`, `README.md`, reasons to `decisions.md`, status here |

## Settings

* Nothing generated in `src/` and `tests/` (Dani, 24.12.2026). Built with `hatchling`, because `setuptools` writes an `egg-info` folder next to the package. The `__pycache__` folders can only be moved per computer, with the environment variable `PYTHONPYCACHEPREFIX`; tried in a copy: with both, the folders stay clean. Neither is in `.gitignore`, so that git shows it when the variable is missing on a computer. Rejected: setting the variable in `pls`, it would reach only the commands that pls starts.
* Line length 100 (Dani, 22.12.2026). The code is written for about that width: 108 lines are longer than 88, 32 longer than 100, 1 longer than 120.
* Coverage minimum 90 %, goal about 95 % (Dani, 22.12.2026), with branches. The reserve matters: right at the minimum the next small change turns CI red, and tests get written for the number. Not worth testing: the Windows console calls in `ui/terminal.py`, only our own mocks would be tested. Linux is about half a point lower than Windows, some code runs only on one of the two.
