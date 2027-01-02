# pls

A small, fast task runner. Quiet when things work, loud when they fail.

```
$ pls check
  ✓ typecheck  351 ms
  ✓ test  14.4 s
✓ check succeeded (took 14.8 s, ended 2026-12-20 15:42:07)
```

When a command fails, pls shows its last 50 lines of output and where the full log is:

```
$ pls typecheck
── typecheck: node node_modules/typescript/bin/tsc --noEmit
src/version.ts(20,14): error TS2322: Type 'string' is not assignable to type 'number'.
── log: .pls/logs/typecheck.log
✗ typecheck FAILED (after 250 ms, ended 2026-12-20 15:42:07)
```

## Why

* **Same commands in every project**, whatever the language: `pls test`, `pls check`, `pls release`.
* **Less noise:** output is buffered and only shown on failure. You keep the overview, and an AI assistant reading the terminal saves tokens.
* **Fast:** about 200 ms per call on Windows, compared to about 1 s for `npm run`.
* **No `--`:** `pls simulate --map 7` passes `--map 7` on to the task.
* **Skips work:** a task with `sources` only runs when they changed.

## Compared to other task runners

As of 22.12.2026, from the official docs of just, Task and mise; `make` and `npm run` from experience, not looked up. Tools change: check the date before relying on it.

| | pls<br>main | [just](https://just.systems/man/en/)<br>1.60 | [Task](https://taskfile.dev)<br>3.55 | [mise](https://mise.jdx.dev/tasks/)<br>2026.x | [make](https://www.gnu.org/software/make/) | [npm run](https://docs.npmjs.com/cli/commands/npm-run-script) |
|---|---|---|---|---|---|---|
| Skip unchanged (sources/outputs) | ✓ | – ¹ | ✓ | ✓ | ✓ | – |
| Output only on failure | ✓ | – | ✓ | ✓ | – | – |
| Elapsed time after a run | ✓ | – ² | – | ✓ | – | – |
| Arguments without `--` | ✓ | ✓ | – | ✓ | – | – |
| Windows without extra shell | ✓ | – ³ | ✓ | ✓ | – | ✓ |
| Progress bar from earlier runs | ✓ | – | – | – | – | – |
| Run times over many runs | ✓ | – | – | ✓ | – | – |
| Values from output, with expectations | ✓ | – | – | – | – | – |
| Strict config checks (unknown keys, YAML traps) | ✓ | ✓ ⁴ | | | – | – |
| Built-in clean, release, install, init | ✓ | – | – | – | – | – |
| Includes | ✓ | ✓ | ✓ | ✓ | ✓ | – |
| Dependencies in parallel | – | ✓ | ✓ | ✓ | ✓ | – |
| Watch mode | – | – | ✓ | ✓ | – | – |
| `.env` files | – | ✓ | ✓ | ✓ | – | – |
| Single binary, no runtime | – (Python) | ✓ | ✓ | ✓ | ✓ | – (Node) |

Empty: not found in the docs we read.\
¹ just 1.54 has an unstable `[cache]`, for script recipes only.\
² just 1.58 can timestamp each command, no total.\
³ just needs `sh` (Git for Windows) or `set shell := ["powershell.exe", "-c"]`.\
⁴ just has its own syntax, so no YAML traps.

Why we wrote pls anyway: [Why our own tool](docs/decisions.md#why-our-own-tool).

## Install

```bash
uv tool install git+https://github.com/dapaulid/pls-run   # or: pipx install git+...
```

This installs two commands, `pls` and `pls-run`. They are identical. Use `pls-run` if another `pls` is on your PATH.

For development: `uv tool install --editable .` in this folder.

## pls.yml

pls looks for `pls.yml` in the current directory and its parents. Tasks run in the directory of that file.

```yaml
include: [pls-common.yml]        # shared tasks; a task of the same name here wins

tasks:
  build:
    desc: build dist/index.html
    run: 'node scripts/build.mjs'
    sources: [src/**, public/**]  # skip when unchanged...
    outputs: [dist/index.html]    # ...and the output still exists

  test:
    desc: all checks
    run: |
      node scripts/run-ts.mjs scripts/checks.ts
      node scripts/run-ts.mjs scripts/regression.ts

  check:
    desc: typecheck + test
    deps: [typecheck, test]

  simulate:
    desc: computer against computer
    run: 'node scripts/run-ts.mjs scripts/simulate.ts'
    output: stream
```

| Key | Meaning | Default |
|---|---|---|
| `desc` | shown by `pls` (the task list) | empty |
| `run` | commands, one per line; empty lines and `#` lines are skipped; stops at the first failure | none |
| `deps` | tasks to run first, in order, each at most once | none |
| `output` | `on-error`: buffer and show only on failure; `stream`: show as it happens, with the progress bar below (for tasks whose output *is* the result; see below); `live`: the command gets the real terminal (for tasks that run forever or draw their own progress) | `on-error` |
| `summary` | when to show the last line (`✓ simulate succeeded (took ...)`): `always`, or `on-error` for tasks that are called again and again and whose output says it all | `always` |
| `shell` | `true`: run each line through the system shell (`cmd` on Windows, `sh` elsewhere) for pipes and the like | `false` |
| `sources` | glob patterns (`**` = any depth); the task is skipped if none of them changed since the last successful run | none |
| `outputs` | glob patterns that must exist for the task to count as up to date | none |
| `report` | values to pull out of the output and show above the last line, with optional expectations (see below); not with `output: live` | none |

A task needs `run` or `deps` (or both).

### Writing `run`

Use exactly two forms. They avoid YAML's traps (a ` #` silently starts a comment, `: ` breaks the line, `\` escapes in double quotes):

* one command: `run: '...'` in **single** quotes (write a `'` inside as `''`),
* several commands: `run: |` followed by indented lines, taken literally.

Inside a command, `"..."` or `'...'` groups words into one argument. There are no escape characters, so Windows paths work as they are.

### Arguments

Everything after the task name goes to the last command of that task: `pls view --map 7` runs `node scripts/run-ts.mjs scripts/view.ts --map 7`. Runs with arguments never use the cache.

### Report

For verbose tools: pull the few values that matter out of the output, show them above the last line, and check them.

```yaml
  measure:
    run: 'measure.exe --all'
    report:
      setpoint:    { match: 'Setpoint: (\S+)' }
      temperature: { match: 'Temperature: (\S+)', equals: '${setpoint}', tolerance: 0.5 }
      pressure:    { match: 'Pressure: (\S+)', min: 900, max: 1100 }
      skipped:     { match: 'skipped (\d+)', optional: true }
      errors:      { match: '^ERROR (.*)', take: all, max: 0 }
```

```
────────────────────────────────────────────────────────────
measure report
────────────────────────────────────────────────────────────
setpoint     20.0
temperature  23.1  (expected 20.0 ± 0.5)
pressure     N/A   (expected a value)
skipped      —
errors       2     (expected at most 0)
  · sensor 3 timeout
  · sensor 7 timeout
────────────────────────────────────────────────────────────
✗ measure FAILED (after 4.2 s, ended 2026-12-21 21:45:12)
```

| Key | Meaning | Default |
|---|---|---|
| `match` | regular expression (Python), searched in each line; the value is group 1, or the whole match without a group | required |
| `take` | `last`, `first`, `all` (a list; the first 20 are shown), `count` (number of matching lines) | `last` |
| `equals` | expected value, text or number; `${name}` is another value of the report | none |
| `tolerance` | with `equals`: allowed difference | 0 |
| `min`, `max` | bounds, inclusive; with `all` and `count` for the number of matches (`max: 0`: must not appear) | none |
| `optional` | a value that is not found is no failure (shown as `—`) | `false` |
| `unit` | shown after the value: `unit: s` gives `4.2 s`, `unit: '%'` gives `96%`; not with `take: all` | none |

* A missed expectation fails the task, even when the command succeeded; then the report says why, and no output tail is shown. A value that is not found counts as missed (red `N/A`), unless it is `optional` or the command itself failed (it may have stopped before printing it).
* If both sides look like numbers they are compared as numbers (`20` equals `20.0`), otherwise as text.
* Color codes are removed before matching, and `\r` counts as a line end.
* With `deps`, all reports come together at the end, the task name in the first column.
* A task that is up to date shows the report of its last run.
* In GitHub Actions the values are also attached to the job (as annotations), and `pls ci` shows them in a table with a column per job.
* Works with `output: on-error` and `stream`, and with `pls -v`. Not with `output: live`, where the command writes to the terminal directly and pls never sees the output.

## Built-in tasks

Every project has these, without a line in `pls.yml`. Without a `pls.yml` there is no project, so only `pls init` works there, which makes one, and `pls nice`, which needs none. A task of the same name in `pls.yml` replaces them.

| Task | What it does |
|---|---|
| `nice` | runs any command with low priority and stops it after 1 min (see below) |
| `clean` | deletes `build/` |
| `clean-all` | deletes everything git ignores (`git clean -fdX`) plus `.pls/`, like a fresh checkout. Lists what it would remove and asks first; `-y` skips the question. Untracked files that git does not ignore stay: they are probably work in progress |
| `install` | installs the dependencies and, if the project offers a command, puts it on PATH as an editable install (it runs the current code, from any console). `package.json`: `npm install`, plus `npm link` if it has `"bin"`. `pyproject.toml` with `[project.scripts]`: `uv tool install --editable .`. Shows each command first; `-n` only shows them |
| `init` | writes a first `pls.yml` in the current directory: a task per npm script (`npm run NAME`, without lifecycle and `pre`/`post` scripts), `test` for Python tests in `tests/`, and `check` with the tests as `deps` (`release` runs it). Never overwrites; an example task when it finds nothing. The only task that works without a `pls.yml` |
| `ci` | waits for the GitHub Actions of the current commit and shows each job; for a failed one the step and the link to its log. Asks GitHub without a login, so it works only for public repositories |
| `push` | `git push`, then waits for the CI like `ci`. Fails if the push or the CI fails; if the CI cannot be checked it only warns. Only runs from a terminal, without asking |
| `release` | tags the version from `CHANGELOG.md` and pushes `main`, the tag and the `release` branch (see below) |
| `timings` | the slowest tasks from earlier successful runs: median, min, max, number of runs, last run. Default the 10 slowest over 1 s; `pls timings 30`, `pls timings test` (tasks starting with "test"), `--min 0` for all. `--reset [TASK]` forgets the runs (all, or of tasks starting with TASK), say after making a task faster |

**Convention:** everything a project generates goes into `build/`. That is why `clean` needs no configuration.

`clean-all` also removes `node_modules/`, `.venv/`, `.env` and local settings, if they are ignored. Read the list before you say yes.

## Nice: low priority and a time limit

For commands of which nobody knows how long they take, such as the scripts an AI assistant writes on the way. The computer stays usable, and nothing runs for longer than expected.

```
pls nice python measure.py              # any command, in the current folder, stopped after 1 min
pls nice --limit 5m python measure.py   # later; or earlier: 30s
pls --nice check                        # a task of pls.yml
pls --nice --limit 3m check             # the limit is for the task and its deps together
```

```
⚠ nice timed out at the limit of 1 min (ended 2027-01-01 09:12:07)
  longer: pls nice --limit 5m ...
```

* At the limit, the command and everything it started are ended at once, without a chance to clean up. If it was changing files, check them.
* The exit code is then 124, as with `timeout` on Linux.
* There is no shell: for pipes and loops, write a script, or use `pls nice bash -c '...'`. With `pls nice` inside a loop, every round has a limit of its own.
* `pls nice` prints nothing of its own when the command worked.

## Releasing

Prepare the release by hand and commit it: the first `##` section of `CHANGELOG.md` names the next version, with an optional title.

```markdown
# Changelog

## 2.1 – Claudy learns to raid

- Claudy breaks open the rival's gate when it is ahead

## 2.0 – Wonder & Diamonds update
...
```

While the version is not decided yet, collect entries under `## Unreleased`; `pls release` refuses until it has a number. Bump version numbers in your project files in the same commit.

Then `pls release`:

1. checks: on `main`, nothing uncommitted, nothing new on `origin/main`, the tag is free, the version is newer than the last tag, `origin/release` can move forward, and the CI is green if the project has GitHub workflows (so push first),
2. runs the `check` task if the project has one,
3. asks (Enter means yes, unless the CI could not be checked, say without network), then creates the annotated tag `v<version>` (title and section text as its message; git signs it if you set `tag.gpgSign`),
4. pushes `main`, the tag and `main` to `release` in one atomic push. If the push fails, the local tag is removed again.

It makes no commits. It only runs from a terminal and always asks; there is no `-y`, because it is the one task that sends something out.

The `release` branch always points at the last release, for example to deploy GitHub Pages from it. It only moves forward.

## Command line

```
pls                 list tasks
pls TASK [ARGS...]  run a task
pls -v TASK         show all output live
pls -f TASK         run even if up to date
pls --nice TASK     low priority, stop after 1 min (--limit 5m: later)
pls -h              help
```

Exit code: that of the failing command, 2 for errors in `pls.yml`, 124 after the time limit of `nice`, 130 after Ctrl+C.

pls keeps its state in `.pls/` (logs, task cache, the parsed `pls.yml` so that an unchanged file starts faster, and earlier run times for the progress bar) and puts a `.gitignore` there, so git ignores it without changes to your project.

Colors: off when output is piped, on with `FORCE_COLOR` or in GitHub Actions, never with `NO_COLOR`.

`output: stream` passes the output on through a pipe, so that the progress bar can stay in the last line below it. The command then sees a pipe instead of a terminal and may leave out its colors, so pls sets `FORCE_COLOR=1` for it (Node and many other tools keep their colors then), unless you set `FORCE_COLOR` or `NO_COLOR` yourself. When pls itself writes to a file or pipe, `stream` behaves exactly like `live`. Use `live` for commands that draw their own progress or redraw the screen.

## Development

```bash
pls check       # format, lint, types and all tests; must pass before every commit
pls format      # format the code and apply safe lint fixes
pls coverage    # all tests with coverage, at least 90 %
```

The tools (ruff, ty, pytest) come through [uv](https://docs.astral.sh/uv/), which sets up `.venv` with the versions from `uv.lock` on first use. Without pls: `uv run python -m pls_run check`. GitHub Actions runs the same on Windows and Linux with Python 3.11 and 3.15.

`git blame` can skip the commit that formatted all code, once per clone: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

Design decisions and what we rejected: [docs/decisions.md](docs/decisions.md).
