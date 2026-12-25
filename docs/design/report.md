# Report: values from the output, with expectations

Status: built 21.12.2026 (Dani and Claude), released with 0.5.0.

## Why

Many tools are verbose. `output: on-error` hides all of it, `-v` shows all of it. But sometimes a few lines in the noise matter: a list of 50 `measurement: xxx` lines of which two are of interest, the number of tests, the warnings. A report pulls these values out and shows them, neatly arranged, above the last line.

Expectations on those values (in a range, equal to a set value) turn this into a sanity check: an existing script gains checks without being changed, and they count for success or failure.

Dani's idea from using pls at work: there pls runs from a `pls.yml` in the home folder as a personal collection of commands, mostly calling other people's scripts and tools.

## Syntax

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

Every entry is a mapping, even with only `match` (Dani): this way it can grow without a second form.

| Key | Meaning | Default |
|---|---|---|
| `match` | regular expression (Python `re`), searched in each line; the value is group 1, or the whole match without a group | required |
| `take` | `last`, `first`, `all` (the list of values), `count` (how many lines matched) | `last` |
| `equals` | the value must be equal to this; `${name}` refers to another value of the same task | none |
| `tolerance` | with `equals`: allowed numeric difference | 0 |
| `min`, `max` | numeric bounds, inclusive; with `all` and `count` they apply to the number of matches (`max: 0` = must not appear) | none |
| `optional` | a missing value is no failure | `false` |
| `unit` | shown after the value and after a missed expectation, never compared; not with `all` (it shows a list) | none |

Why these choices:

* **Fixed keys rather than an expression language** (`value > 900 and ...`): an expression language needs a parser or `eval`, the kind of tricky thing we do not build ourselves. Fixed keys are checked strictly like the rest of `pls.yml` (typos get a suggestion).
* **Real regular expressions** rather than placeholders like `'collected {n} items'`: Dani knows them, and placeholders would be one more small language to learn. Placeholders could come later as a shorthand.
* **Comparison**: if both sides read as numbers, as numbers (`20` equals `20.0`), otherwise as text.
* **`${name}`** as known from shells and Docker Compose. Without the `$`, `equals: setpoint` would be ambiguous (text or reference?). A reference to an unknown name is a config error.
* **`take: last`** by default: final results usually come at the end.
* **`unit`** (Dani, 23.12.2026): `coverage %  96` looked odd, `coverage  96%` reads naturally. With a space (`4.2 s`), except `%`, as in the progress bar.
* **`max: 0`** covers "fail as soon as this appears" (say a tool that prints `ERROR` but still exits with 0); no separate key needed.

## Rules

* **A missing value is a missed expectation**: if the command succeeded but a `first`/`last` value was not found, the task fails. Better fail loudly than miss a changed output format. Exceptions: `optional: true`; `all` and `count` are never missing (none found is 0).
* **If the command itself failed**, missing values are shown but not judged again: it may have stopped before printing them.
* **Expectations decide like the exit code**: a task with a missed expectation fails, pls exits with 1, the task cache forgets it.
* **Colors and `\r`**: ANSI escape codes are removed before matching (`stream` sets `FORCE_COLOR`, and `Pressure: (\S+)` would no longer match), `\r` counts as a line end (counters that overwrite their line).
* **`re` is imported only when a task has a report** (`report.py` is loaded only then): it costs about 11 ms at startup (see `decisions.md`). So `pls.yml` checks the structure of a report, but a pattern is compiled only when the task runs; an invalid one stops pls there with exit code 2, like any config error. Found while building: on Dani's Windows machine Python imports `re` at startup anyway (even `python -c "import sys"`, probably a `.pth` file in site-packages), so the saving does not show there; it may elsewhere (CI, Linux).

## In GitHub Actions

There pls also attaches the values to the job, and `pls ci` shows them side by side (25.12.2026, `core/ci_report.py`, reasons in `decisions.md` under ci).

## Which output modes

The report needs to read the output, so it works where pls reads through a pipe:

| Mode | Report |
|---|---|
| `on-error` | yes (buffered anyway) |
| `stream` | yes |
| `stream`, pls itself writing to a file or pipe | yes, but today `stream` then behaves like `live`; with a report it must keep reading through the pipe (no status line, no `FORCE_COLOR`) |
| `-v` | yes, by showing the output like `stream` for tasks with a report |
| `live` | **config error** with the hint "use `output: stream`" |

`live` stays the real terminal (decided with Dani 21.12.2026): through a pipe, commands lose colors, their own progress bars, full-screen output, and many buffer their output in blocks instead of lines. Without losses this would need a pseudo terminal; ConPTY on Windows is not in the standard library (`pywinpty`, a second dependency).

## Display

Decided with Dani from three previews (21.12.2026). The last line always says only whether it worked, so that someone who wants nothing more reads only that line. The report comes before it, between dim rules, titled with the task that was called in the normal color and "report" dim (Dani, after trying it: reading from the top, one sees at once what it is about):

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

* No indent at the start of a line after a rule (Dani); only list entries are indented.
* Missed values red, the expectation after them dim, all `(expected ...)` in one column.
* `N/A` red for a missing value: something is not as expected. A dash `—`, dim, for a missing optional value.
* Lists: the count on the value's line (just the number: the matches need not be whole lines), the entries below.
* The summary line stays as it is, no reason added ("pressure not found"): it is long enough with the time (Dani); the red value says why.
* When only expectations failed and the command itself succeeded, the last 50 lines of output are not shown: the report says what is wrong. The path to the full log is still shown.
* Tasks without a report look as today, without rules.

With several tasks (deps), all reports come at the end, the task name as first column, only on its first row (variant B of three):

```
✗ test: exit code 1
────────────────────────────────────────────────────────────
check report
────────────────────────────────────────────────────────────
lint  warnings  0
test  tests     42
      failed    2  (expected at most 0)
        · tests/test_io.py::test_read
        · tests/test_io.py::test_write
────────────────────────────────────────────────────────────
✗ check FAILED (after 9.8 s, ended 2026-12-21 21:45:12)
```

Rejected: a block per task with the name as a heading (variant A: much height for tasks with one value), `task.name` (variant C: the name repeats, values move far right).

## Up to date

A task skipped as up to date shows the report of its last successful run: it is kept with the fingerprint in the task cache (`.pls/cache.json`). A failed run removes the entry anyway.

## Later, not now

* **Named parameters for tasks** (`pls measure --setpoint 20`, then `${setpoint}` in `equals` and in `run`). Today pls passes arguments on without knowing them. A topic of its own, taken after this one (decided with Dani 21.12.2026).
* **Presets for known tools** (`report: pytest`): only after we have experience with reports, if at all.
* Placeholders instead of regular expressions, as a shorthand.

Rejected: reading progress from the output (`[12/100]`) for the progress bar (Dani, 21.12.2026). Our estimate from earlier runs works well except on the first run and is universal; many tools' own progress figures are wrong anyway.

* Rows in the order of `pls.yml`, failed ones too, so the report always looks the same (Dani).
* Long lists show the first 20 entries, then `… 30 more, see .pls/logs/measure.log`.

## Open

* Should `pls timings`-like data (the values over several runs) be kept? Not planned; would be a feature of its own.
