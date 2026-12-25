"""Runs the benchmarks in benchmarks/: how long they take, or where the time goes.

    python tools/bench.py [NAME]             times (pls bench)
    python tools/bench.py --profile [NAME]   slowest functions and imports (pls profile)

NAME selects the benchmarks with this text in their name.

A benchmark is a function `bench_<name>` in `benchmarks/bench_<topic>.py`. It
runs in a temporary folder, each time in a fresh Python, so that imports count.
Import what you measure inside the function, or it is loaded before. A function
`setup` in the same file prepares the folder once and is not measured.

The times are compared with those of the last release, the branch `release` on
origin: same computer, same moment, taking turns. A benchmark that got slower
than SLOWER_LIMIT fails. One that does not run with the old code is only timed.
"""

from __future__ import annotations

import ast
import io
import os
import pstats
import statistics
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

FOLDER = Path("benchmarks")
SRC = Path("src")
OUT = Path("build/profile")

RELEASE_BRANCH = "origin/release"  # always at the last tag, see pls release
RELEASES = Path("build/bench")  # the source of the release, one folder per commit
# Measured 25.12.2026 (docs/decisions.md): the same code differs by up to 3 % on
# a quiet computer, by up to 13 % on one with every core busy.
SLOWER_LIMIT = 0.15

RUNS = 10  # the median of these; one more before them warms up the disk cache
ROWS = 10  # per table of the profile
TOO_SMALL = 0.01  # share of the total; less is not worth a row

# How cProfile names the files of these functions.
IMPORT_SYSTEM = "<frozen importlib"
BUILT_IN = "~"

# Started with `python -c`, so that as little as possible is loaded already.
CALL = "import sys; sys.path.insert(0, sys.argv[1]); import {module}; {module}.{function}()"
PROFILE = """\
import cProfile, sys
sys.path.insert(0, sys.argv[1])
import {module}
profile = cProfile.Profile()
profile.runcall({module}.{function})
profile.dump_stats(sys.argv[2])
"""


class BenchmarkError(Exception):
    pass


class Place:
    """Where a benchmark runs: which source, in which prepared folder."""

    def __init__(self, src: Path, folder: str) -> None:
        self.folder = folder
        self.env = dict(os.environ, PYTHONPATH=str(src.resolve()))


class Benchmark:
    def __init__(self, module: str, name: str, doc: str, has_setup: bool) -> None:
        self.module = module
        self.name = name
        self.doc = doc
        self.has_setup = has_setup

    def prepare(self, place: Place) -> None:
        if self.has_setup:
            self._python(place, CALL, "setup")

    def run(self, place: Place) -> float:
        """The seconds of the whole process, as a user feels it."""
        start = time.perf_counter()
        self._python(place, CALL, self.name)
        return time.perf_counter() - start

    def profile(self, place: Place, target: Path) -> None:
        self._python(place, PROFILE, self.name, args=[str(target.resolve())])

    def imports(self, place: Place) -> str:
        """What Python says about the import times (-X importtime)."""
        return self._python(place, CALL, self.name, options=["-X", "importtime"])

    def _python(
        self,
        place: Place,
        code: str,
        function: str,
        options: list[str] | None = None,
        args: list[str] | None = None,
    ) -> str:
        code = code.format(module=self.module, function=function)
        command = [sys.executable, *(options or []), "-c", code, str(FOLDER.resolve())]
        result = subprocess.run(
            command + (args or []),
            cwd=place.folder,
            env=place.env,
            check=False,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            raise BenchmarkError(f"{self.module}.{function} failed:\n{result.stderr.rstrip()}")
        return result.stderr


# --- Public API ---------------------------------------------------------------


def main(argv: list[str]) -> int:
    profiling = argv[:1] == ["--profile"]
    names = argv[1:] if profiling else argv
    if len(names) > 1 or any(n.startswith("-") for n in names):
        print("usage: [NAME]", file=sys.stderr)
        return 2
    wanted = names[0] if names else ""
    benchmarks = [b for b in find(FOLDER) if wanted in b.name]
    if not benchmarks:
        print(f"no benchmark with '{wanted}' in its name in {FOLDER}/", file=sys.stderr)
        return 2
    try:
        if profiling:
            show_profiles(benchmarks)
            return 0
        return show_times(benchmarks)
    except BenchmarkError as e:
        print(e, file=sys.stderr)
        return 1


def find(folder: Path) -> list[Benchmark]:
    """All benchmarks, read from the source without importing it."""
    found = []
    for path in sorted(folder.glob("bench_*.py")):
        functions = [
            node
            for node in ast.parse(path.read_text(encoding="utf-8")).body
            if isinstance(node, ast.FunctionDef)
        ]
        has_setup = any(f.name == "setup" for f in functions)
        for f in functions:
            if f.name.startswith("bench_"):
                doc = (ast.get_docstring(f) or "").split("\n")[0]
                found.append(Benchmark(path.stem, f.name, doc, has_setup))
    return found


def show_times(benchmarks: list[Benchmark]) -> int:
    """The table of times; 1 if a benchmark got too slow."""
    release = _release()
    too_slow = False
    changes = []
    rows = [["(only Python)", _ms(_times(_empty_python)), "", "", "what an empty Python takes"]]
    for benchmark in benchmarks:
        current, old = _measure(benchmark, release)
        change = _change(current, old)
        if change > SLOWER_LIMIT:
            # Perhaps the computer was busy with something else: look again.
            current, old = _measure(benchmark, release)
            change = _change(current, old)
        note = benchmark.doc
        if change > SLOWER_LIMIT:
            too_slow = True
            note = f"TOO SLOW (limit {_percent(SLOWER_LIMIT)})"
        if old:
            changes.append((change, _short(benchmark)))
        old_cells = [_ms(old), _percent(change)] if old else ["", "new"]
        rows.append([_short(benchmark), _ms(current), *old_cells, note])
    if release is None:
        rows = [[row[0], row[1], row[4]] for row in rows]
        _table(["benchmark", "current ms", ""], rows)
        print(f"\nmedian of {RUNS} runs; no {RELEASE_BRANCH} to compare with")
    else:
        _table(["benchmark", "current ms", "release ms", "change", ""], rows)
        version = _git("describe", "--tags", "--always", RELEASE_BRANCH)
        print(f"\nmedian of {RUNS} runs each, taking turns; release is {version}")
        if changes:
            change, name = max(changes)
            end = ", too slow" if too_slow else ""
            print(f"slowest change: {_percent(change)} ({name}){end}")  # for the report in pls.yml
    return 1 if too_slow else 0


def show_profiles(benchmarks: list[Benchmark]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for i, benchmark in enumerate(benchmarks):
        target = OUT / f"{_short(benchmark)}.pstats"
        with _prepared(benchmark, SRC) as place:
            benchmark.run(place)  # warm up
            benchmark.profile(place, target)
            imports = benchmark.imports(place)
        if i:
            print()
        print(f"=== {_short(benchmark)}: {benchmark.doc}\n")
        _table(["function", "where", "own %", "total %", "calls"], function_rows(target))
        print()
        _table(["import", "own ms", "total ms"], import_rows(imports, benchmark.module))
        print(f"\nfull profile: {target.as_posix()}")


def function_rows(target: Path) -> list[list[str]]:
    """The functions with the most time of their own.

    Finding and reading modules is one row: its dozen of functions say nothing
    about our code, the table of imports does.
    """
    stats = pstats.Stats(str(target)).stats  # ty: ignore[missing-attribute]  # not in the stubs
    total = sum(own for _, _, own, _, _ in stats.values())
    loading = 0.0
    rows = []
    for (file, line, name), (_, calls, own, cumulative, callers) in stats.items():
        if IMPORT_SYSTEM in file:
            loading += own
            continue
        for_imports = sum(t[2] for caller, t in callers.items() if IMPORT_SYSTEM in caller[0])
        if file == BUILT_IN:
            loading += for_imports
            own -= for_imports
        where = "built in" if file == BUILT_IN else f"{_shown(file)}:{line}"
        rows.append((own, cumulative, _plain(name), where, str(calls)))
    rows.append((loading, loading, "(loading modules)", "see imports", ""))
    rows.sort(key=lambda row: -row[0])
    return [
        [name, where, f"{100 * own / total:.0f}", f"{100 * cumulative / total:.0f}", calls]
        for own, cumulative, name, where, calls in rows[:ROWS]
        if own >= TOO_SMALL * total
    ]


def import_rows(text: str, module: str) -> list[list[str]]:
    """The slowest imports. `total` includes what the module itself imports, but
    only what nobody imported before: loading it later may save less."""
    # Everything up to the benchmark's own file is the start of Python.
    text = text.partition(f" {module}\n")[2]
    rows = []
    for line in text.splitlines():
        # import time:   own us | total us |   module (indented by depth)
        parts = line.removeprefix("import time:").split("|")
        if line.startswith("import time:") and parts[0].strip().isdigit():
            rows.append((int(parts[1]), int(parts[0]), parts[2].strip()))
    rows.sort(reverse=True)
    return [[name, f"{own / 1000:.1f}", f"{total / 1000:.1f}"] for total, own, name in rows[:ROWS]]


# --- Internals ----------------------------------------------------------------


def _release() -> Path | None:
    """The source of the last release, unpacked once per commit."""
    commit = _git("rev-parse", "--verify", "--quiet", RELEASE_BRANCH)
    if not commit:
        return None
    target = RELEASES / commit
    if not target.is_dir():
        command = ["git", "archive", "--format=zip", commit, SRC.as_posix()]
        archive = subprocess.run(command, check=False, capture_output=True)
        if archive.returncode != 0:
            raise BenchmarkError(archive.stderr.decode(errors="replace").rstrip())
        zipfile.ZipFile(io.BytesIO(archive.stdout)).extractall(target)
    return target / SRC


def _git(*args: str) -> str:
    """The output of git, empty if it fails or is missing."""
    try:
        result = subprocess.run(["git", *args], check=False, capture_output=True, text=True)
    except FileNotFoundError:
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _measure(benchmark: Benchmark, release: Path | None) -> tuple[list[float], list[float]]:
    """Seconds with the current code and with the release, taking turns. The
    second list is empty when there is nothing to compare with."""
    with _prepared(benchmark, SRC) as place:
        benchmark.run(place)  # an error in the current code must show
        if release is not None:
            try:
                with _prepared(benchmark, release) as old_place:
                    benchmark.run(old_place)
                    pairs = [(benchmark.run(place), benchmark.run(old_place)) for _ in range(RUNS)]
                return [new for new, _ in pairs], [old for _, old in pairs]
            except BenchmarkError:
                pass  # made for the current code, the release cannot run it
        return _times(partial(benchmark.run, place)), []


def _change(current: list[float], old: list[float]) -> float:
    """0.1 is 10 % slower. Compared pair by pair: this varies less than comparing
    the medians, since both of a pair met the same conditions."""
    if not old:
        return 0.0
    return statistics.median(new / before for new, before in zip(current, old, strict=True)) - 1


def _times(run: Callable[[], float]) -> list[float]:
    run()  # warm up, not counted
    return [run() for _ in range(RUNS)]


def _percent(change: float) -> str:
    percent = round(100 * change)
    return f"{percent:+} %" if percent else "0 %"  # not "-0 %"


def _ms(seconds: list[float]) -> str:
    return f"{1000 * statistics.median(seconds):.0f}"


def _empty_python() -> float:
    start = time.perf_counter()
    subprocess.run([sys.executable, "-c", "pass"], check=True, stdin=subprocess.DEVNULL)
    return time.perf_counter() - start


@contextmanager
def _prepared(benchmark: Benchmark, src: Path) -> Generator[Place, None, None]:
    with tempfile.TemporaryDirectory() as folder:
        place = Place(src, folder)
        benchmark.prepare(place)
        yield place


def _short(benchmark: Benchmark) -> str:
    return benchmark.name.removeprefix("bench_")


def _plain(name: str) -> str:
    """`<built-in method nt.stat>` -> `nt.stat`"""
    return name.removeprefix("<built-in method ").removesuffix(">") if " method " in name else name


def _shown(file: str) -> str:
    """Our own files from the project folder, others by their last two parts."""
    path = Path(file)
    if path.is_relative_to(Path.cwd()) and ".venv" not in path.parts:
        return path.relative_to(Path.cwd()).as_posix()
    return "/".join(path.parts[-2:])


def _table(header: list[str], rows: list[list[str]]) -> None:
    """Text to the left, numbers to the right."""
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    numbers = [
        bool(rows) and all(_is_number(row[i]) for row in rows if row[i]) for i in range(len(header))
    ]
    for row in [header, ["-" * width for width in widths], *rows]:
        cells = [
            cell.rjust(width) if number else cell.ljust(width)
            for cell, width, number in zip(row, widths, numbers, strict=True)
        ]
        print("  ".join(cells).rstrip())


def _is_number(text: str) -> bool:
    return text.strip("+-% ").replace(".", "", 1).isdigit()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
