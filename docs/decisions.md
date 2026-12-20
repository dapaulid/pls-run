# Decisions

Started 20.12.2026 by Dani and Claude. Newest additions at the end of each section.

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

## Language: Python

Dani knows Python best for tooling (also C/C++, JS/TS). Go would start faster (a few ms instead of about 100 ms), but the difference does not matter next to `npm run` (about 1 s), and Dani can maintain Python himself.

## Distribution: from GitHub with uv or pipx

`uv tool install git+https://github.com/dapaulid/pls-run`. Isolated environment, PyYAML comes along. CI installs it the same way. Package name `pls-run`, commands `pls` and `pls-run`.

Rejected: keeping it only local (it would lie around and be forgotten); publishing to PyPI (not needed for now).

## Name

`pls` reads naturally ("pls test") and is short. There is a niche `ls` replacement also called `pls`. Which one runs depends on PATH order, so `pls-run` is installed as a second, unambiguous name.

Rejected: names from our code word (no connection to the tool, and public repos end up in training data).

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

* Default `on-error`: buffer, show a live status line with time (on a terminal only), on failure the last 50 lines of the failing command, full log in `.pls/logs/<task>.log`.
* Always a summary: `✓ check succeeded (took 9.8 s)` or `✗ test FAILED`.
* Output that goes to a pipe is UTF-8 (Python on Windows would write in the ANSI code page, which turned `✓` into `?`).

Not done (for now): the last line of output in the summary. In economy1267 the last line is a timestamp from `run-ts.mjs`, so it would add nothing.

## Caching

Fingerprint = commands plus path, size and modification time of each source file. Up to date when the fingerprint matches the last successful run and every `outputs` pattern matches a file. A failure clears the entry. Size and mtime rather than content hashes, for speed; `pls -f` when in doubt.

## Built-in tasks instead of a shared file

First plan: shared tasks in a `pls-common.yml` in Dani's private claude-collaboration repo, copied into each project. Rejected (20.12.2026): CI cannot read the private repo, and copies go stale. Since pls is our own tool, shared tasks are built in (`builtins.py`), updated with `uv tool upgrade pls-run`, and a project overrides one with a task of the same name.

## clean and clean-all

* Convention: everything generated goes into `build/`. So `clean` is just "delete build/", no list of paths per project.
* `clean-all` for a fresh checkout is a separate task, not a flag, because it destroys much more (`node_modules/`, `.env`, local settings). It lists everything and asks; without a terminal it refuses unless `-y` is given.
* `git clean -X` (ignored files only), not `-x`: untracked files that are not ignored are probably new work.
* git does not list `.pls/` (its own `.gitignore` ignores itself), so `clean-all` removes it explicitly.
* Names rejected: `pristine` (unclear), `reset` (means something else in git), `fresh` (not a verb like the others).

## Ideas (not done)

* Startup: importing pls takes about 67 ms (measured with `python -X importtime`), of which yaml 22 ms and dataclasses 15 ms. Possible: cache the parsed `pls.yml` as JSON (skips yaml), plain classes instead of dataclasses.
* Running deps in parallel.
* `release` as a built-in task (changelog, tag, release branch, push).
