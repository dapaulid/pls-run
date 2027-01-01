# Decisions

Started 20.12.2026 by Dani and Claude. Newest additions at the end of each section. Parked ideas are in `ideas.md`.

## Why our own tool

We compared just, Task (go-task) and mise against our requirements (20.12.2026):

| Requirement | just | Task | mise |
|---|---|---|---|
| Caching (skip unchanged) | no | yes | yes |
| Show output only on failure | no | yes (`error_only`) | no |
| Summary with time | no | no | no |
| Arguments without `--` | yes | **no** (`task x -- --map 7`) | yes |
| Windows without extra shell | needs `sh` | yes | `cmd /c` |

None does all of it, and the summary needed our own code anyway. Task came closest, but `--` before arguments was a no-go for Dani. Writing our own also means no third-party binary on the machine and full control.

Looked again on 22.12.2026, from the official docs, for the comparison matrix in the README: **mise now meets all five requirements.** Its output mode `summary` prints nothing while a task runs and everything if it fails, it prints the elapsed time after each task, and `mise tasks history --summary` shows runs, median and last run per task, much like `pls timings`. We do not know whether mise could do this on 20.12. and we missed it, or whether it is new. The other entries above still hold (just: `[cache]` only unstable and for script recipes; Task: arguments still after `--`).

We keep pls (Dani and Claude, 22.12.2026): the progress bar from earlier runs, the report with expectations, the built-in tasks (`release`, `install`, `init`, `clean`) and strict checks of `pls.yml` exist only here, and we understand every line and can shape it to how we work. But "none does all of it" is no longer true for mise.

## Language: Python

Dani knows Python best for tooling (also C/C++, JS/TS). Go would start faster (a few ms instead of about 100 ms), but the difference does not matter next to `npm run` (about 1 s), and Dani can maintain Python himself.

## Distribution: from GitHub with uv or pipx

`uv tool install git+https://github.com/dapaulid/pls-run`. Isolated environment, PyYAML comes along. CI installs it the same way. Package name `pls-run`, commands `pls` and `pls-run`.

Projects install it in CI from the `release` branch (`pipx install git+https://github.com/dapaulid/pls-run@release`), not from a tag (20.12.2026): while pls is young, pinning a tag would mean editing every project's CI on each release. A release has passed pls's own tests. Switch to tags once pls is stable and used more widely.

Rejected: keeping it only local (it would lie around and be forgotten); publishing to PyPI (not needed for now).

## Development tools

uv, ruff, ty, pytest, coverage and CI on Windows and Linux (22.12.2026). Reasons, measurements and traps: [design/toolchain.md](design/toolchain.md). In short:

* **Development dependencies of this project**, pinned in `uv.lock`; users of pls get only PyYAML. Rejected: shipping the tools with pls for all our projects. One pls update could turn every project's CI red at once, and pytest and ty need the project's own environment anyway.
* **ty, not mypy**: they found the same problems once the code was annotated, ty is faster and comes from the makers of uv and ruff. It is young (1.0 since 1.12.2026), but going back to mypy would be easy.
* **Coverage at least 90 %** (Dani), checked in CI, not in `pls check`: it doubles the time.
* No git hooks: `pls check` and CI are enough.

## Name

`pls` reads naturally ("pls test") and is short. There is a niche `ls` replacement also called `pls`. Which one runs depends on PATH order, so `pls-run` is installed as a second, unambiguous name.

Rejected: names from our code word (no connection to the tool, and public repos end up in training data).

## Source folders

24.12.2026, with 19 files in one folder (our limit is about 8 to 12): one folder per topic, `config`, `core`, `builtins`, `ui`, `util`, similar to Dani's other projects. Who may import whom is in `CLAUDE.md`. `config.py` and `ui.py` were split along their sections; `runner.py` stays whole, it is almost only one class.

Cost: about 3 ms per start (median 100 to 103 ms for `pls -l`, 40 runs each, twice), for more files to open. Rejected: only a folder for the built-in tasks, since the 12 remaining files would have been a mix of topics.

## Benchmarks

24./25.12.2026, Dani's idea: `benchmarks/` next to `tests/`, with `pls bench` (how long, like `test`: is it fine?) and `pls profile` (where the time goes, like `coverage`: a closer look). Two tasks, because a profiler slows the program down. Ordinary tasks of the project, nothing built into pls.

* **Own typical runs, not the tests**: tests cover special cases and spend their time preparing them.
* **Not in `check`**: times depend on what else the computer does.
* **A fresh Python per run**, since the start of pls is mostly imports. `bench` measures the whole process, as the user feels it.
* Rejected: `pls profile TASK` for any task. pls does not know what a command starts (Node, Python, `uv run`), and would have to switch on a profiler from outside.
* **Compared with the last release** (branch `release`), same computer, taking turns (25.12.2026). It answers our question, "did we make it slower?", for any kind of work, with one limit for all (15 %). Rejected: a maximum in ms, it depends on the computer and how busy it is (`up_to_date`: 104 ms quiet, 391 ms with every core busy). A ratio to an empty Python stays the same there (2.29 and 2.37), but only because our benchmarks do mostly what an empty Python does; it would not hold for long calculations or much disk access.
* **How reliable**: the same code against itself, 10 runs, differs by up to 3 % on a quiet computer. With every core busy up to 13 % compared pair by pair, 21 % by the medians, so we take pairs and measure again before failing. When busy, a real slowdown can also be missed (a slow import: +64 % quiet, +10 % busy).
* **In the CI** on Windows and Linux with the newest Python, for now only to look at (`continue-on-error`, 25.12.2026): we do not know yet how much the times vary on GitHub's computers. Once a few pushes show that the limit holds, it can fail the CI.
* **Known gap**: several releases, each a little slower, stay under the limit. The table shows the change every time.
* **Read the imports with care**: a module counts for whoever imports it first. `difflib` showed 13 ms, loading it only when needed saved 3 ms, because `json` needs `re` anyway. Try it, then measure with `pls bench`.

## File format: YAML (`pls.yml`)

Dani finds YAML the most readable for small files. TOML would need no dependency (`tomllib`), but loading PyYAML costs about 20 ms, the same as `tomllib`.

YAML's traps are handled by convention and checks:

* `run` is written either as `'...'` (single quotes, literal) or as a `|` block. Not with double quotes: they treat `\` as an escape and break Windows paths.
* pls rejects unknown keys (with a suggestion), duplicate keys, non-text values (`run: yes` becomes `true` in YAML) and task names YAML reads as something else (`no:`).

## Running commands

* Without a shell by default, split by our own rules (whitespace, quotes, no escapes). This is the same on every platform and faster. `shell: true` for pipes and the like.
* Not `shlex`: in POSIX mode it eats backslashes in Windows paths.
* Programs are found with `shutil.which`, so `.cmd` and `.exe` work on Windows.
* Buffered tasks get no stdin, so a command waiting for input fails instead of hanging invisibly.

## Output

### Buffering

Default `on-error`: buffer, show a live status line with time (on a terminal only), on failure the last 50 lines of the failing command, full log in `.pls/logs/<task>.log`.

Output that goes to a pipe is UTF-8 (Python on Windows would write in the ANSI code page, which turned `✓` into `?`).

### Summary line

Always a summary: `✓ check succeeded (took 9.8 s, ended 2026-12-20 15:42:07)`, `✗ test FAILED (after ...)`, `⚠ test interrupted (after ...)` (yellow: Ctrl+C is not a failure), `✓ test is up to date (checked ...)`. The result is colored, the details in parentheses gray, so they do not distract from it. Date and time (ISO) since 20.12.2026, Dani's wish, so that Claude, who has no clock, always knows when it was. "ended" rather than "on": a bare time after the duration could be read as the start. "took" for success, "after" for failure and interruption (they did not get done).

After Ctrl+C the last lines of the output are shown, as after a failure (22.12.2026). Reason: `pls coverage -f` gave `-f` to pytest, where it means "wait for changes", and seemed to hang; the log said so, the screen did not. Rejected: a hint when an option of pls follows the task name, not needed (Dani).

`⚠` is followed by U+FE0E (text presentation): without it Windows Terminal drew a wide emoji that covered the space after it (seen by Dani 20.12.2026; tried `⚠`, `⚠︎`, `▲`, `!`).

In the task list, built-in tasks have cyan names; the gray "(built-in)" stays for output without colors.

Not done (for now): the last line of output in the summary. In economy1267 the last line is a timestamp from `run-ts.mjs`, so it would add nothing.

`summary: on-error` in `pls.yml` (25.12.2026): no last line when the task worked. Reason: Claude calls `pls play` in economy1267 dozens of times per match, and every line costs tokens. It uses the switch that built-in tasks like `timings` already had, is called like the mode of `output`, and counts for the task that was called, not for its `deps`. A `report` is still shown. A task that is up to date then prints nothing at all. Rejected: a command line option (one would have to type it every time, the opposite of saving).

### Progress bar

Dani's idea, built 20.12.2026. `… test  ━━━━━━━━━━━━──────── 56%  ETA 6 s  <command>` in the status line, so only on a terminal.

Look chosen by Dani from four variants side by side (a preview script): a thin line, filled part cyan, empty part gray, 20 cells (full blocks `█░` showed a black seam where filled meets empty); the bar right after the name, so that it stays in place while the numbers change width; `56%` without a space; the remaining time ("ETA") instead of `4.2 s / ~10 s`, because that is what an impatient user wants to know; in whole seconds, rounded up, and in the normal color (tenths in gray flickered too much, Dani). Name, bar, percent and ETA are in the normal color, only the command at the end is gray. The progress part has a fixed width, so the command does not move when a number gains a digit; only the switch to "longer than usual" moves it, once.

No status line for a task that usually takes less than 1 s, it only flickered (Dani, 23.12.2026: use the measurement we have anyway). Without an earlier run, or when such a task takes longer, the line appears after 1 s; so a short task that hangs still shows. Rejected: a fixed delay for all tasks, since those just above it still flash.

While the line is shown, the cursor waits at its start, and erasing means "from the cursor to the end of the screen" (23.12.2026). Reason: a terminal that gets narrower wraps the line onto several rows, and erasing only the last one left pieces behind. The cursor stays at the start of the wrapped line, so this needs no width. Rejected: computing from the width how many rows to erase. While the user drags the window edge the width is out of date as soon as we read it: pieces stayed in the Windows console, and in VS Code it erased output above the line. Tested with a window edge moving every 30 ms in the Windows console. A test that resizes only between two draws does not show the problem.

Known and left as it is: in VS Code on Windows pieces still stay behind when the terminal gets narrower. There the cursor does not stay at the start of a wrapped line (`reflowCursorLine`), and on which row it lands depends on the way there. Tried and dropped (23.12.2026): counting rows once the width has settled (sometimes erased output above the line); hiding the line while the width changes, with free columns on the right (clean in a rebuilt VS Code terminal, not in the real one). Not worth more code for something that rarely shows (Dani).

The status line is cut by visible characters (`ui.clip`), since it now has several colors; by hand, not with `re`, which would add 11 ms to every start.

After each successful command task pls stores the duration in `.pls/timings.json`, not in the task cache (there a failure removes the entry). Failed runs are not stored: they often stop early and would make the estimate too short. The key is task plus arguments (variant A, Dani's choice: `simulate --map 7` and `simulate --stats 100` differ a lot; the alternative "no bar with arguments" would have left exactly the long runs without one). The estimate is the median of the last 5 runs, not the mean, so one run under load does not throw it off.

Past the estimate the bar stops at 99% (100% would read as done while it still runs) and the ETA becomes `longer than usual, 16 s so far` (Dani's wording; "so far" provisional), because with another Claude at work runs took 3 to 5 times as long.

At most 200 keys, the least recent go first: tokens and file names as arguments make many unique keys. Written like the task cache (read again, change only one's own entry), but write errors are swallowed: only a nicer status line is lost. No bar in live output (`-v`, `output: live`), where there is no status line, and none for built-in tasks.

### pls timings

Dani's idea, 20.12.2026. The slowest tasks from `.pls/timings.json` as a table: task, median, min, max, runs, last run. The sort value right after the name, the count near the end (Dani).

Median and min/max rather than mean ± standard deviation: run times scatter upwards only (load from another Claude), and one run at 50 s among four at 11 to 14 s gives `20.2 ± 14.9 s`, a time no run took, while the median stays at 13.4 s and the 50 s shows as max. It is also the number the progress bar expects. Entries with a median under 1 s are hidden to filter noise (`--min`); a closing line says how many, so nothing seems lost.

For the statistics the file keeps 20 runs per key and the time of the last run; the bar still uses the median of the latest 5, so that it follows a task that got faster or slower. The first format (a bare list of runs, a few hours old) is still read.

Look chosen by Dani from three previews (plain columns; plus a bar; framed with box characters): the median bright with a bar like the progress bar, so you see at a glance what eats the time; the rest gray; a vertical line after the name and a rule under the header, so that row and column headers both stand apart. No summary line after the table (`Task.summary = False`): "✓ timings succeeded (took 0 ms)" under a table is noise; a failure (wrong arguments) still says so.

`--reset [TASK]` forgets the runs (Dani, 20.12.2026), for after a task got faster: the bar follows within 3 runs anyway, but the 20 runs of the statistics would mix old and new times. An option of the command that shows the data rather than a separate `timings-reset`, so it is easy to find. No question first: only measurements are lost, and they come back. With `N` or `--min` it refuses: `--reset --min 5` could be meant as "only the slow ones", better refuse than forget more than meant.

### output: stream

Dani's wish, 20.12.2026. Live output and the progress bar at once, for tasks like `simulate` whose output is the result but which take a while. pls reads the output through a pipe and writes it to stdout above the status line: clear the status line, write, the next tick (0.1 s) draws it again. After a half line (a prompt, a counter with `\r`) the bar waits for the line to end, since clearing it would erase that text. A half line at the end gets a newline, so the summary has its own line.

Decoded as UTF-8 incrementally, so a character split between two reads stays whole (other encodings become `?`: stream is for our own scripts). stdin stays connected, so questions still work.

The pipe costs the command its terminal, and many tools then leave out colors; so pls sets `FORCE_COLOR=1` (Node and many others honour it; Python only from 3.13, for its own tracebacks), but only when pls itself writes to a terminal and the user has set neither `FORCE_COLOR` nor `NO_COLOR`. Without a terminal `stream` is `live`: no status line to keep, and forced colors would end up as garbage in a file or pipe (Dani).

A new value rather than changing `live`: `dev` runs forever in watch mode (no estimate), and commands that draw their own progress need the real terminal. Considered: (B) buffer and print at the end (simpler, but no output until the end), (C) progress in the tab and taskbar with `OSC 9;4` (tried 20.12.2026: nothing shows in the VS Code terminal or the classic console, only Windows Terminal supports it, and it is not installed here), (D) a scroll region with the bar in the last row as apt does (colors always kept, but pls and the command write to the terminal at the same time, an escape sequence can be cut in two, and a command that clears the screen or a resized window breaks it).

## Caching

Fingerprint = commands plus path, size and modification time of each source file. Up to date when the fingerprint matches the last successful run and every `outputs` pattern matches a file. A failure clears the entry. Size and mtime rather than content hashes, for speed; `pls -f` when in doubt.

Two pls at once (20.12.2026): each used to rewrite the whole `.pls/cache.json` from what it read at its start, so it could bring back an entry the other had just removed after a failure, and the failed task counted as up to date. Now `remember` and `forget` read the file again and change only their own entry (test `TaskCacheTest`). Left: the moment between reading and writing, about a millisecond. Rejected for now: one file per task (no window at all for different tasks, but a new format, and task names would have to be valid file names); a lock file (more code for a millisecond).

## Config cache (`.pls/config.json`)

Added 20.12.2026. Importing yaml was 25 of the 70 ms pls adds to a bare Python start. Now the result of parsing each YAML file is kept as JSON, keyed by the file's absolute path and stamped with its size and mtime (like `sources`). json is imported anyway, so a hit costs almost nothing.

Measured (median of 40 alternating runs, economy1267's `pls.yml`, Windows, Python 3.12): `pls` 137 ms before, 113 ms after; bare Python is about 55 ms.

| Possible saving (measured 20.12.2026) | ms |
|---|---|
| yaml (this cache) | 25 |
| dataclasses (pulls in inspect, ast, dis) | 15 |
| hashlib and difflib, imported only when needed | 8 |

Design, and why:

* Only parsing is cached, per file. All checks run every time, so messages and behavior do not depend on the cache, built-in tasks (which hold Python functions) need nothing, and includes need no dependency tracking: each file has its own stamp, and the list of includes is in the parent's (cached) data.
* Written only after the whole config passed all checks. JSON turns every key into text: a task named `no:` (False in YAML) would come back as `"false"` and slip through the "is not text" check. Checked data holds only text keys, text, lists of text, booleans and null, which survive JSON unchanged. Errors are never cached.
* stat before reading. If the file changes in between, the new content is stored with the old stamp (one extra parse next time). The other order would store old content with the new stamp and keep it.
* No `sort_keys`: task order matters (listing, overrides).
* Written only after a parse, so an ordinary start writes nothing. Failed writes are ignored (read-only folder); the cache is only a speed-up. The version of pls and a format number (`CACHE_FORMAT`) are stored; a mismatch empties it.
* `-f` does not bypass it (it means "run the task anyway", something else); `pls clean-all` removes it. `clean-all` does not count `.pls/` when it holds only this file, since every run writes it again.
* Temp files for atomic writes carry the process id (`config.json.<pid>.tmp`), for this cache and the task cache: `pls dev` and `pls test` can run at the same time.

Rejected: caching the whole parsed config (would need include tracking and cannot store built-in tasks); `marshal` instead of JSON (binary, hardly faster, json is loaded anyway).

## No dataclasses or typing on the start path

Added 20.12.2026. dataclasses pulls in inspect, ast and dis (nothing else in pls needs them), typing was only there for `Callable`. `Task`, `Config` and `Outcome` are plain classes now, `Callable` comes from `collections.abc`, which Python loads at startup anyway. `Section` in `release.py` stays a dataclass: that module loads only for `pls release`.

Cost: names appear twice (parameter and `self.x = x`), no automatic `__repr__` and `==` (nothing used them). Dani likes dataclasses; the trade was accepted because only three small classes are affected.

Measured with both changes (same method as above): `pls` 139 ms before, 94 ms after (config cache 113 ms).

## Built-in tasks instead of a shared file

First plan: shared tasks in a `pls-common.yml` in Dani's private claude-collaboration repo, copied into each project. Rejected (20.12.2026): CI cannot read the private repo, and copies go stale. Since pls is our own tool, shared tasks are built in (`builtins/`), updated with `uv tool upgrade pls-run`, and a project overrides one with a task of the same name.

## nice

Dani's idea, 01.01.2027. Our rule was that Claude announces commands that take longer than a minute, and it often failed, because Claude had to guess the time first. Now pls enforces the limit, and Claude only has to remember `nice`. The low priority keeps the computer usable meanwhile.

Both for commands and for tasks, because both were the problem. From Claude's transcripts up to 01.01.2027 (rough: waiting for a permission counts, too):

| Kind | Commands | over 1 min |
|---|---|---|
| tasks of pls | 1076 | 124 |
| scripts in `scratchpad/` | 720 | 128 |
| scripts within the command | 462 | 22 |
| others | 1340 | 46 |

* **Names:** not `pls run`, where nobody expects a limit (Dani). `nice` is known from Unix for the low priority. The switch `--nice` rather than a key in `pls.yml`, to decide it each time (Dani).
* **The message** is yellow, like `interrupted`, and names `nice` as the cause (Dani).
* **One way for both:** `cli.py` turns `pls nice X` into the built-in task `nice` with a limit. At the limit pls interrupts itself, so that everything ends as after Ctrl+C, with the last lines of the output. Then it ends all processes that are left.
* **All processes, not only the command:** otherwise the workers of a pool would go on. On Windows pls puts itself into a job, before it starts anything; on Linux it becomes the "subreaper", so that orphans stay its descendants, and finds them in `/proc`. Rejected: a process group of its own for the command, because then Ctrl+C no longer reaches it.
* **Refused when the command is called like a task:** `pls nice test` would run the program `test` of Git Bash, which does nothing.
* **No last line on success,** as with `summary: on-error`: it is called again and again.

Left out for now: limiting the cores (the low priority should do; measure if it does not), and a hook in Claude Code that refuses commands without `nice` (a simple rule is usually enough; count again with the transcripts).

Startup time unchanged: the code is loaded only when it is used.

## clean and clean-all

* Convention: everything generated goes into `build/`. So `clean` is just "delete build/", no list of paths per project.
* `clean-all` for a fresh checkout is a separate task, not a flag, because it destroys much more (`node_modules/`, `.env`, local settings). It lists everything and asks; without a terminal it refuses unless `-y` is given.
* `git clean -X` (ignored files only), not `-x`: untracked files that are not ignored are probably new work.
* git does not list `.pls/` (its own `.gitignore` ignores itself), so `clean-all` removes it explicitly.
* Names rejected: `pristine` (unclear), `reset` (means something else in git), `fresh` (not a verb like the others).

## release

Dani's idea (20.12.2026): we write `CHANGELOG.md` by hand and commit it before the release. Its top section names the version and title. So `pls release` needs no arguments, no typing of a title, and makes no commit: it checks, tags and pushes. `## Unreleased` collects entries while the version is open; renaming it is part of preparing the release, together with bumping version numbers in project files (which pls cannot know about).

Rejected:

* pls computing the version (`pls release minor`) and writing the changelog from commit messages: needs a commit by pls and a typed-in title, and generated changelogs read worse than written ones.
* A `version` hook task to update project files: unnecessary once the version is set by hand before the release.
* A `-y` for release: it is the only task that sends something out; a person at a terminal must confirm. On Windows, `isatty()` is also true for `NUL`, so `ui.interactive()` asks the console itself.

Details: one `git push --atomic origin main v2.1 main:refs/heads/release`, so either everything arrives or nothing. Without force, `release` can only fast-forward. If the push fails, the local tag is deleted so the next try starts clean.

Enter means yes at the question before the tag (Dani, 24.12.2026: he trusts the workflow by now, and all checks have passed at that point). Ctrl+C, no input or a typo still mean no. `clean-all` keeps no as default: it deletes files that git cannot bring back.

The CI must be green (24.12.2026): `release` stops when it failed, still runs, or the commit is not pushed. Without an answer from GitHub (no network, private repository, no run for this commit) it warns, and Enter no longer means yes: refusing would block a release for a reason that may have nothing to do with the code.

## ci

Dani's wish (24.12.2026): see the CI result without opening the browser. `pls ci` waits for all runs of the current commit and lists their jobs.

* **GitHub's public API without a login**, with `urllib`. No token to store, nothing to install, works on every machine. The price: only public repositories, no logs (hence the link), and 60 requests per hour, so it asks every 15 s.
* Rejected: GitHub's own `gh run watch`. It can show logs and private repositories, but must be installed and logged in on every machine, and `release` could not count on it. Can be added when we miss the logs.

Reports of the CI (25.12.2026): the values of every `report:` that pls runs in GitHub Actions appear in `pls ci` and `pls push`, one row per value, one column per system.

* **The report is the note.** Dani wanted something generic that looks like the local report. In GitHub Actions pls prints its report as annotations (`::notice ...`), which the API gives out without a login, unlike the log. A new value needs only its line in `pls.yml`.
* **One table for all jobs** rather than values below each job: the systems are there to be compared. Only jobs with values get a column. With many systems it would get too wide; Dani uses only Windows and Linux.
* Costs one request per job. If they fail, `pls ci` warns and still says whether the CI passed.
* For `bench` only the slowest change: a value per benchmark would need a line in `pls.yml` for each new one.

Certificates on Windows (29.12.2026): `pls ci` failed with `certificate has expired`, although GitHub sent a valid chain. Windows still kept an "ISRG Root X2" that expired on 15.09.2025, in its store for intermediate certificates (`CA`). Python loads that store too, and OpenSSL prefers what it finds there to what the server sends.

* **On Windows only the store `ROOT`.** Servers send their intermediates themselves, so nothing is missing, and the verification stays complete. Checked with Python 3.12 and 3.15: GitHub answers; expired, wrong host and untrusted root are still refused.
* Rejected: leaving out only expired certificates. Works too, but each one has to be loaded and checked on its own.
* Rejected: clearing the verification flags of OpenSSL (`TRUSTED_FIRST`, `STRICT`, `PARTIAL_CHAIN`). Tried one by one, none helped.
* Rejected: deleting the certificate from Windows. Helps only one computer, and it may come back.
* Rejected: a package. `truststore` lets Windows itself verify and is the one to take if pls ever talks to more servers than GitHub; for one address not worth a second dependency.

`pls push` (24.12.2026): Dani typed it by mistake, and it was a good idea, since `git push` and then `pls ci` is what one does after every commit. It does not ask, because typing `push` says it all, and runs only from a terminal, so that no AI assistant pushes by accident. Rejected: `pls ci` offering to push. A command for looking should stay harmless.

## install

Dani's goal (20.12.2026): after `pls install` all dependencies are there, and if the project offers a command line tool, it works in every console and always runs the current code, so it can be tried anywhere. Two steps, detected from files every project has anyway:

| File | Dependencies | Command on PATH, editable (only if the project has one) |
|---|---|---|
| `package.json` | `npm install` | `npm link` (has `"bin"`) |
| `pyproject.toml` | part of the next step | `uv tool install --editable .` (has `[project.scripts]`) |

* Shows each command before running it (`$ npm install`), runs it live (installs take time and may ask questions). `-n` only shows them.
* Checked 20.12.2026 with separate folders (`UV_TOOL_DIR`, `UV_TOOL_BIN_DIR`, `npm_config_prefix`): both are editable (an edit works without reinstalling) and safe to repeat. A plain `uv tool install --editable .` again also picks up new dependencies, no `--force` needed. uv warns by itself when its bin folder is not on PATH.
* uv, not pip or pipx: pip without a venv installs into the machine's Python (mixes projects, refused on many Linux systems); pipx is not installed here, uv is.
* A Python project without `[project.scripts]` (a library) gets a note, nothing is installed: where its dependencies should go (which venv) is open until a project needs it.
* Only npm and Python for now; more (say CMake) when a project needs them.
* pls does not reinstall itself (found 20.12.2026, right after releasing 0.2.0): `pls install` in pls-run made uv delete the `Scripts` folder of the running `pls.exe`. Windows refused, and pls was left half installed (`No module named 'pls_run'`); `uv tool install --editable .` by hand repaired it. My earlier check missed it because there the tool being installed was not the one running. uv rewrites the executables on every install, so this is not only about version changes. Now pls compares the folder it runs from (`sys.prefix`, uv names it after the tool) with the project name and prints the command to run instead, on every system so that pls behaves the same everywhere. Rejected: handing over to uv after pls exits (`os.execv` on Windows starts a new process while the launcher may still hold `pls.exe`, a race).

Rejected for now (20.12.2026): running pls-run's own tests through `uv run` (own `.venv` with PyYAML) or with pls's own Python. Testing a tool with itself is a chicken-and-egg problem, and two ways to run the tests are confusing. The tests keep running with the normal Python, which needs PyYAML.

## init

Dani's idea (20.12.2026), after `pls` in an empty folder said only "no pls.yml". Like `uv init`, `npm init`, `git init`.

* **pls.yml marks the project** (decided with Dani): it is also the root for every built-in task. Without it pls would have to guess the root (the current folder? the git root?), and `clean` in a folder pls does not know could delete someone else's `build/` (a CMake build folder, say). So without `pls.yml` only `init` works, and the error message points to it. Considered: built-ins without `pls.yml` (`install` right after a clone would be handy), rejected as less consistent and riskier; one `pls init` costs a second.
* **Only what is certain** ("B in klein", Dani): a task per npm script (`npm run NAME`; npm's lifecycle scripts and `pre`/`post` scripts left out, npm runs those by itself), `test` for `tests/test_*.py` (unittest, our convention), `check` with `test` as dep, because `pls release` runs `check`. A name that is taken stays with the first (npm's `test` before Python's). With nothing found an example task, so the file is valid and runs. Considered: a bare template with comments (A), rejected: right away usable is nicer; its comments are in the header now.
* Never overwrites. Below a project (a `pls.yml` in a parent) it writes one anyway and says so: why else type `pls init` there.
* Loads what it wrote and removes it again if that fails (a bug in pls, never the user's).
* Later perhaps more structure (`CLAUDE.md`, `README.md`, `docs/`, `build/`) for uniform projects (Dani). Kept out for now: that is our habit, not a task runner's job.
