# CLAUDE.md

pls (package `pls-run`): a small task runner in Python. Reads `pls.yml`, runs tasks, buffers output and shows it only on failure, prints a summary with time. User docs in `README.md`, design decisions and rejected alternatives in `docs/decisions.md` (one section per topic: read the one you work on), parked ideas in `docs/ideas.md`, designs of larger features in `docs/design/` (one file each, with a status line; it stays there once built).

How Dani and Claude work together is in Dani's private repo `claude-collaboration` (loaded via `~/.claude/CLAUDE.md`). Everything in this repo is English.

## Commands

```bash
pls check                                     # lint, types and all tests (pls runs on itself, see pls.yml)
pls coverage                                  # all tests with coverage and the uncovered lines (in .pls/logs/coverage.log); minimum 90 %, checked in CI
pls bench [NAME]                              # how long the benchmarks in benchmarks/ take now and in the last release, taking turns; fails when one is more than 15 % slower. Not part of check: 10 s, and unreliable when the computer is busy
pls profile [NAME]                            # where their time goes: slowest functions and imports
pls format                                    # format and apply safe lint fixes (ruff); goes into the same commit as the change
uv run pytest -n 4                            # only the tests (about 7 s); uv creates .venv from uv.lock
uv run pytest -k report                       # only tests whose name contains "report"
PYTHONPATH=src python -m pls_run [args]       # run from source without installing
uv tool install --editable .                  # install pls and pls-run from this folder (editable); not `pls install`: pls cannot replace itself while it runs
```

## Layout

One folder per topic, as in Dani's other projects. Who may import whom:

| Folder | Task | May use |
|---|---|---|
| `util/` | helpers that know nothing about tasks | nothing |
| `ui/` | everything on the terminal | nothing |
| `config/` | reading and checking `pls.yml` | `util`, `ui` only for annotations |
| `core/` | running tasks | `util`, `ui`, `config` |
| `builtins/` | the tasks pls brings along | all of the above |

`cli.py` connects them. One lazy import goes the other way: `config/loader.py` asks `builtins/tasks.py` for the list of built-in tasks. The `__init__.py` of the folders hold only a docstring: import from the file (`from ..config.model import Task`), so that nothing loads by accident. A new built-in task is a file in `builtins/`, loaded lazily in `tasks.py`.

Files in `src/pls_run/`:

| File | What |
|---|---|
| `cli.py` | command line; options before the task name, everything after goes to the task |
| `config/model.py` | `Task`, `Config`, `ConfigError`: what pls.yml becomes in memory |
| `config/loader.py` | finds and loads `pls.yml` with its includes |
| `config/validation.py` | strict checks of a task and its report (unknown keys, YAML traps) |
| `config/parse_cache.py` | caches parsed files in `.pls/config.json`, so yaml is not imported when nothing changed |
| `config/yaml_reader.py` | parses YAML, refuses duplicate keys; imports yaml, so loaded only when a file must be parsed |
| `config/commands.py` | splits a command line (whitespace and quotes, no escapes, same on every OS) |
| `core/runner.py` | dependency order, running commands, buffering, failure output, summary |
| `core/cache.py` | fingerprints for `sources`/`outputs` (`.pls/cache.json`), with the last report of a task |
| `core/report.py` | `report`: values from the output (regex), expectations, the block above the last line; loaded only when a task has one (imports `re`) |
| `core/ci_report.py` | reports in GitHub Actions: written as annotations by the runner, read and shown as a table by `pls ci` |
| `core/nice.py` | the time limit of `pls nice` and `--nice`; loaded only then |
| `core/timings.py` | earlier run times per task and arguments (`.pls/timings.json`), median as estimate for the progress bar, table for `pls timings` |
| `builtins/tasks.py` | the list of built-in tasks, with `clean`, `clean-all` and `timings`; convention: generated files go into `build/`. The files below are loaded only when used |
| `builtins/init.py` | `pls init`: a first pls.yml from npm scripts and Python tests |
| `builtins/install.py` | `pls install`: npm install/link, uv tool install --editable |
| `builtins/ci.py` | `pls ci`: result of the GitHub Actions for the current commit (public API, no login); `is_green` for `release` |
| `builtins/nice.py` | `pls nice COMMAND`: runs the command; the limit is set in `cli.py`, as for `--nice` |
| `builtins/push.py` | `pls push`: git push, then the CI result; only from a terminal |
| `builtins/release.py` | `pls release`: version from CHANGELOG.md, checks, tag, atomic push |
| `ui/console.py` | messages (`ui.error`, `ui.warning`, `ui.note`), questions, colors, symbols, status line with progress bar |
| `ui/terminal.py` | terminal or pipe, UTF-8 when piped, ANSI on Windows |
| `ui/text.py` | cuts text to a width, formats times |
| `util/state.py` | the `.pls/` folder: file stamps (size, mtime), atomic JSON writes with a per-process temp file |
| `util/process_tree.py` | low priority, and ending everything pls has started (a job on Windows, `/proc` on Linux) |
| `util/git.py` | calls git for the built-in tasks; a missing git is an ordinary failure |
| `util/exitcodes.py` | exit codes with a fixed meaning (124, 127, 130) |
| `util/suggest.py` | "did you mean ...?" for mistyped names |

Tests:

| File | What |
|---|---|
| `tests/project.py` | `Project`: a temp folder with a `pls.yml`, runs `python -m pls_run` in it |
| `tests/conftest.py` | same colors in GitHub Actions as on our machines |
| `tests/test_<topic>.py` | mostly end-to-end tests; `test_run.py` for running tasks, `test_builtins.py` for the small built-in tasks, the others are named after their module |

Benchmarks, the counterpart to tests: a function `bench_<name>` in `benchmarks/bench_<topic>.py`, run by `tools/bench.py` (how to write one is at its top). Few, and typical for daily use.

## Rules

* Startup time matters (Dani: "always for fast tools"). Check `pls bench` and `pls profile` before and after adding imports; import heavy modules lazily. Never import yaml at module level: the config cache exists to skip it. No dataclasses or typing on the start path either (`collections.abc` for `Callable`; names needed only in annotations go into an `if TYPE_CHECKING:` block with our own `TYPE_CHECKING = False`, see `ui/console.py`); `release.py` may use them, it loads only for `pls release`. A test checks all four.
* When YAML parsing changes (loader, constructors), raise `CACHE_FORMAT` in `config/parse_cache.py`, or old cache entries survive in editable installs.
* Everything is annotated, private functions and tests too (ruff `ANN`), and `pls typecheck` runs ty for Windows and Linux. For code of one platform ask `sys.platform` or `os.name` in an `if`, which ty understands.
* Tools and settings: `pyproject.toml`, `uv.lock`, reasons and known traps in `docs/design/toolchain.md`. Tool updates (`uv lock --upgrade`) are a commit of their own.
* Only dependency is PyYAML. Python 3.11 or newer (3.10 is out of support since October 2026; 3.11 brings `tomllib`).
* Must behave the same on Windows (PowerShell, Git Bash) and Linux (CI).
* New keys in `pls.yml` need validation in `config/validation.py`, a test, and a row in the README table.

## Releasing

Same flow as in every project of ours: collect entries in `CHANGELOG.md` under `## Unreleased`; to prepare a release set `__version__` in `src/pls_run/__init__.py` (the only place, `pyproject.toml` reads it) and rename the heading to `## <version> – Title`; a test checks both match. Dani runs `pls release`, never Claude. Projects pick up a release through the `release` branch.
