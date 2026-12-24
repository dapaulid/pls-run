# CLAUDE.md

pls (package `pls-run`): a small task runner in Python. Reads `pls.yml`, runs tasks, buffers output and shows it only on failure, prints a summary with time. User docs in `README.md`, design decisions and rejected alternatives in `docs/decisions.md` (one section per topic: read the one you work on), parked ideas in `docs/ideas.md`, designs of larger features in `docs/design/` (one file each, with a status line; it stays there once built).

How Dani and Claude work together is in Dani's private repo `claude-collaboration` (loaded via `~/.claude/CLAUDE.md`). Everything in this repo is English.

## Commands

```bash
pls check                                     # lint, types and all tests (pls runs on itself, see pls.yml)
pls coverage                                  # all tests with coverage and the uncovered lines (in .pls/logs/coverage.log); minimum 90 %, checked in CI
pls format                                    # format and apply safe lint fixes (ruff); goes into the same commit as the change
uv run pytest -n 4                            # only the tests (about 7 s); uv creates .venv from uv.lock
uv run pytest -k report                       # only tests whose name contains "report"
PYTHONPATH=src python -m pls_run [args]       # run from source without installing
uv tool install --editable .                  # install pls and pls-run from this folder (editable); not `pls install`: pls cannot replace itself while it runs
```

## Layout

| File | What |
|---|---|
| `src/pls_run/cli.py` | command line; options before the task name, everything after goes to the task |
| `src/pls_run/config.py` | loads and strictly validates `pls.yml` (includes, unknown/duplicate keys, YAML traps); caches parsed files in `.pls/config.json` so yaml is not imported when nothing changed |
| `src/pls_run/runner.py` | dependency order, running commands, buffering, failure output, summary |
| `src/pls_run/builtins.py` | built-in tasks (`clean`, `clean-all`, `install`, `push`, `ci`, `release`); convention: generated files go into `build/` |
| `src/pls_run/init.py` | `pls init`: a first pls.yml from npm scripts and Python tests; loaded only when used |
| `src/pls_run/install.py` | `pls install`: npm install/link, uv tool install --editable; loaded only when used |
| `src/pls_run/release.py` | `pls release`: version from CHANGELOG.md, checks, tag, atomic push; loaded only when used |
| `src/pls_run/ci.py` | `pls ci`: result of the GitHub Actions for the current commit (public API, no login); `is_green` for `release`; loaded only when used |
| `src/pls_run/push.py` | `pls push`: git push, then the CI result; only from a terminal; loaded only when used |
| `src/pls_run/exitcodes.py` | exit codes with a fixed meaning (127, 130) |
| `src/pls_run/git.py` | calls git for `clean-all` and `release`; a missing git is an ordinary failure |
| `src/pls_run/cache.py` | fingerprints for `sources`/`outputs` (`.pls/cache.json`), with the last report of a task |
| `src/pls_run/report.py` | `report`: values from the output (regex), expectations, the block above the last line; loaded only when a task has one (imports `re`) |
| `src/pls_run/state.py` | the `.pls/` folder: file stamps (size, mtime), atomic JSON writes with a per-process temp file |
| `src/pls_run/commands.py` | splits a command line (whitespace and quotes, no escapes, same on every OS) |
| `src/pls_run/timings.py` | earlier run times per task and arguments (`.pls/timings.json`), median as estimate for the progress bar, table for `pls timings` |
| `src/pls_run/ui.py` | messages (`ui.error`, `ui.warning`, `ui.note`), questions, colors, symbols, status line with progress bar, UTF-8 when piped |
| `tests/test_pls.py` | end-to-end tests: temp project, runs `python -m pls_run` |

## Rules

* Startup time matters (Dani: "always for fast tools"). Check `python -X importtime -m pls_run` before adding imports; import heavy modules lazily. Never import yaml at module level: the config cache exists to skip it. No dataclasses or typing on the start path either (`collections.abc` for `Callable`; names needed only in annotations go into an `if TYPE_CHECKING:` block with our own `TYPE_CHECKING = False`, see `ui.py`); `release.py` may use them, it loads only for `pls release`. A test checks all four.
* When YAML parsing changes (loader, constructors), raise `CACHE_FORMAT` in `config.py`, or old cache entries survive in editable installs.
* Everything is annotated, private functions and tests too (ruff `ANN`), and `pls typecheck` runs ty for Windows and Linux. For code of one platform ask `sys.platform` or `os.name` in an `if`, which ty understands.
* Tools and settings: `pyproject.toml`, `uv.lock`, reasons and known traps in `docs/design/toolchain.md`. Tool updates (`uv lock --upgrade`) are a commit of their own.
* Only dependency is PyYAML. Python 3.11 or newer (3.10 is out of support since October 2026; 3.11 brings `tomllib`).
* Must behave the same on Windows (PowerShell, Git Bash) and Linux (CI).
* New keys in `pls.yml` need validation in `config.py`, a test, and a row in the README table.

## Releasing

Same flow as in every project of ours: collect entries in `CHANGELOG.md` under `## Unreleased`; to prepare a release set `__version__` in `src/pls_run/__init__.py` (the only place, `pyproject.toml` reads it) and rename the heading to `## <version> – Title`; a test checks both match. Dani runs `pls release`, never Claude. Projects pick up a release through the `release` branch.
