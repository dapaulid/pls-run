"""Runs the benchmarks in benchmarks/: how long they take, or where the time goes.

    python tools/bench.py [NAME]             times (pls bench)
    python tools/bench.py --profile [NAME]   slowest functions and imports (pls profile)

NAME selects the benchmarks with this text in their name.

A benchmark is a function `bench_<name>` in `benchmarks/bench_<topic>.py`. It
runs in a temporary folder, each time in a fresh Python, so that imports count.
Import what you measure inside the function, or it is loaded before. A function
`setup` in the same file prepares the folder once and is not measured.
"""

from __future__ import annotations

import ast
import pstats
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

FOLDER = Path("benchmarks")
OUT = Path("build/profile")
# The median of these; one more before them warms up the disk cache. Measured
# 25.12.2026: medians of 10 vary by 103 to 108 ms, of 20 by 103 to 105 ms.
RUNS = 10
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


class Benchmark:
    def __init__(self, module: str, name: str, doc: str, has_setup: bool) -> None:
        self.module = module
        self.name = name
        self.doc = doc
        self.has_setup = has_setup

    def prepare(self, folder: str) -> None:
        if self.has_setup:
            self._python(folder, CALL, "setup")

    def run(self, folder: str) -> float:
        """The seconds of the whole process, as a user feels it."""
        start = time.perf_counter()
        self._python(folder, CALL, self.name)
        return time.perf_counter() - start

    def profile(self, folder: str, target: Path) -> None:
        self._python(folder, PROFILE, self.name, args=[str(target.resolve())])

    def imports(self, folder: str) -> str:
        """What Python says about the import times (-X importtime)."""
        return self._python(folder, CALL, self.name, options=["-X", "importtime"])

    def _python(
        self,
        folder: str,
        code: str,
        function: str,
        options: list[str] | None = None,
        args: list[str] | None = None,
    ) -> str:
        code = code.format(module=self.module, function=function)
        command = [sys.executable, *(options or []), "-c", code, str(FOLDER.resolve())]
        result = subprocess.run(
            command + (args or []),
            cwd=folder,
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
        else:
            show_times(benchmarks)
    except BenchmarkError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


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


def show_times(benchmarks: list[Benchmark]) -> None:
    rows = [["(only Python)", *_times(_empty_python), "what an empty Python takes"]]
    for benchmark in benchmarks:
        with _prepared(benchmark) as folder:
            measured = _times(partial(benchmark.run, folder))
        rows.append([_short(benchmark), *measured, benchmark.doc])
    _table(["benchmark", "median ms", "min ms", ""], rows)


def show_profiles(benchmarks: list[Benchmark]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for i, benchmark in enumerate(benchmarks):
        target = OUT / f"{_short(benchmark)}.pstats"
        with _prepared(benchmark) as folder:
            benchmark.run(folder)  # warm up
            benchmark.profile(folder, target)
            imports = benchmark.imports(folder)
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


def _times(run: Callable[[], float]) -> list[str]:
    """Median and minimum in ms."""
    run()  # warm up, not counted
    seconds = [run() for _ in range(RUNS)]
    return [f"{1000 * statistics.median(seconds):.0f}", f"{1000 * min(seconds):.0f}"]


def _empty_python() -> float:
    start = time.perf_counter()
    subprocess.run([sys.executable, "-c", "pass"], check=True, stdin=subprocess.DEVNULL)
    return time.perf_counter() - start


@contextmanager
def _prepared(benchmark: Benchmark) -> Generator[str, None, None]:
    with tempfile.TemporaryDirectory() as folder:
        benchmark.prepare(folder)
        yield folder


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
    return text.replace(".", "", 1).isdigit()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
