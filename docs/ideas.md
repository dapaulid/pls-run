# Ideas

Parked ideas, not done yet. When one is built, its design and reasons move to `decisions.md`; when one is rejected, it moves there too, with the reason.

* Startup: yaml, dataclasses and typing are off the start path since 20.12.2026 (see `decisions.md`). Left: hashlib and difflib only when needed (about 8 ms, close to the noise).
* Running deps in parallel. Parked 20.12.2026: everything is fast enough; pick it up when a slow flow gets annoying. Draft from then: opt-in per task (`parallel: true` on the task whose deps may overlap), because existing files may rely on the list order without saying so; buffered tasks in parallel, live ones (`output: live`, `-v`) alone; on a failure let running tasks finish, start no new ones, show all results. Measure first: in economy1267 `test` already uses all cores, so `check` would gain at most part of the typecheck time.
* Branch names `main`, `release` and remote `origin` are fixed; make them configurable if a project needs it.
* Our Python toolchain built into pls (Dani, 22.12.2026): the tasks `format`, `lint`, `typecheck`, `test` and `coverage` as built-ins, and a command (`pls toolchain`?) that compares a project's settings and versions with our template and updates them on request. The versions stay in the project. Wait for the second Python project, then we know what is really common.
* `pls init` suggests `python -m unittest` for Python tests. Change it to our toolchain (`uv run pytest`) once that is built in.
* ty's rule `missing-type-argument` (say `dict[str, str]` instead of `dict`): about 30 places on 22.12.2026. Would make the types of reports and cache entries more exact.
