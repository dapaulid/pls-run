# Changelog

## Unreleased

- New built-in task `pls nice COMMAND`: runs any command with low priority and stops it, with everything it started, after 1 min (`--limit 5m` for longer). `pls --nice [--limit 5m] TASK` does the same for a task with its `deps`
- Fix: on Windows `pls ci`, `pls push` and `pls release` could not reach GitHub (`certificate has expired`) when Windows still kept an old intermediate certificate

## 0.7.0 – Side by side

- `pls ci` and `pls push` show the values of every `report` from the CI, one column per system. Needs this version of pls in the CI, too
- New `summary: on-error` for a task: no last line (`✓ ... succeeded`) when it worked, for tasks that are called again and again. Failures still say so

## 0.6.0 – pls push

- New built-in task `pls ci`: waits for the GitHub Actions of the current commit and shows each job, for a failed one the step and the link. Needs no login, so only for public repositories
- New built-in task `pls push`: `git push`, then the same wait and result as `pls ci`. Only from a terminal
- `pls release` refuses when the CI failed or is still running, or when the commit is not pushed yet (only for projects with GitHub workflows)
- `pls release`: Enter now means yes at the question before the tag (`[Y/n]`); `pls clean-all` still needs a clear yes

## 0.5.0 – Reports

- New `report` for a task: values pulled out of the output with regular expressions, shown above the last line, with expectations (`equals`, `tolerance`, `min`, `max`) that fail the task when missed, and a `unit`
- Tasks that usually take less than 1 s no longer show a status line, which only flickered
- Ctrl+C shows the last lines of the output, as a failure does: they often say what a task that seems to hang was waiting for
- Fix: resizing the Windows console while the progress bar is shown left pieces of it behind (in VS Code it still does)
- Fix: on Linux `pls clean-all` always listed `.pls/` and never said `nothing to remove`
- Fix: `pls install` reported success when `pyproject.toml` was broken; now it stops and says what is wrong
- Fix: `pls release` crashed without git; now it says `git not found`

## 0.4.0 – pls init

- New built-in task `pls init`: writes a first `pls.yml` (npm scripts, Python tests, `check`); without a `pls.yml`, pls points to it
- Fix: with `output: live` or `stream`, a missing program showed only `✗ FAILED`; now it says `command not found: ...`

## 0.3.0 – Progress bar

- Progress bar from earlier runs in the status line: `… test  ━━━━━━━━━━━━──────── 56%  ETA 6 s`, or `longer than usual` past the usual time. Kept per task and arguments in `.pls/timings.json`
- New `output: stream`: output shown as it happens, with the progress bar below it (`FORCE_COLOR=1` for the command, so it keeps its colors)
- Summary lines end with date and time, details in gray: `✓ check succeeded (took 9.8 s, ended 2026-12-20 15:42:07)`
- Ctrl+C shows `⚠ test interrupted (after 61.0 s, ...)` in yellow instead of a red failure
- Built-in tasks have cyan names in the task list
- New built-in task `pls timings`: the slowest tasks with median, min, max, runs and last run (`[N] [TASK] [--min SECONDS]`, default the 10 slowest over 1 s); `pls timings --reset [TASK]` forgets them
- Fix: `pls install` in pls-run itself broke the installed pls on Windows; now it says to run `uv tool install --editable .` instead

## 0.2.0 – pls install, faster start

- New built-in task `pls install`: dependencies, and the project's own command on PATH (editable): npm install / npm link, uv tool install --editable
- Starts a third faster (about 90 instead of 133 ms): an unchanged `pls.yml` is read from `.pls/config.json` instead of being parsed again, and the start no longer imports dataclasses and typing
- `pls release` pushes quietly: one line instead of git's progress output (errors and prompts still show)
- Fix: with two pls running at once, a failed task could count as up to date
- Needs Python 3.11 or newer (was 3.10, which is out of support)

## 0.1.1 – Colors in cmd.exe

- Fix: colors in cmd.exe after git ran (showed as ←[32m)

## 0.1.0 – First version

- Tasks in `pls.yml`: `run`, `deps`, `desc`, `include`, strict checks against YAML traps
- Output only on failure (last 50 lines, full log in `.pls/logs/`), summary with time
- Arguments pass through without `--`
- Skips tasks whose `sources` did not change
- Built-in tasks `clean`, `clean-all` and `release`
