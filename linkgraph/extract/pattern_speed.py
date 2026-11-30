"""Warn when an extraction pattern runs slowly on adversarial text, before a long corpus pass rather than during it.

    python3 -m linkgraph.extract.pattern_speed [--timeout SECONDS]

One pattern with nested repetition, `^(?:[A-Z0-9&-]+\\s*)+$`, could split a run of capitals in exponentially many ways and
hung the all-years pass for an hour on one filing. This runs every pattern of the extraction modules over strings built to
provoke backtracking (`RUNS` of one character, `WORDS` such as capitalised or all-capital names and lists), each ending in
a character that makes a match fail late. A pattern is reported when:
- it does not finish within the timeout, which catches exponential backtracking; or
- on a run of words, its time grows far faster than the text: more than `GROWTH_LIMIT` times when the text is `SCALE` times
  longer, once the longer run takes over `FLOOR_SECONDS`, which catches quadratic and worse without depending on the
  machine's speed.

A regular expression cannot be interrupted from within the process, so patterns run in a worker process that is killed when
one exceeds the timeout. Collected: compiled patterns held at module level (alone or in tuples, lists and dicts), and
patterns written as string literals in calls such as `re.search(r"...", text)`. A pattern built at run time inside a
function is not seen."""

from __future__ import annotations

import argparse
import ast
import importlib
import json
import os
import re
import select
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from . import arm_tags

REPO = Path(__file__).resolve().parents[2]
# The worker imports this module by name: run with -m, `__name__` is "__main__" and names nothing importable.
WORKER_MODULE = "linkgraph.extract.pattern_speed"
# The corpus pass and the check on its links: every module they import holds patterns that run on filing text.
CORPUS_ENTRIES = ("annotation/corpus_links.py", "annotation/verify_corpus.py")


def corpus_modules() -> tuple[str, ...]:
    """The dotted names of every package module the corpus pass imports, found from the imports, not listed by hand."""
    return tuple("linkgraph." + name.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
                 for name in arm_tags.closure(CORPUS_ENTRIES) if name != "__init__.py")


SHORT = 250
SCALE = 8
GROWTH_LIMIT = 30.0       # linear growth is about SCALE; quadratic about SCALE ** 2
FLOOR_SECONDS = 0.05
TIMEOUT_SECONDS = 5.0
# Each unit is repeated to a length, then "!" is added, which few patterns accept there. Runs of one character are only
# required to finish at SHORT: a passage's white space is collapsed and its words are short, so a pattern slow only in the
# length of one word or one gap never meets a long one, but exponential backtracking shows on a short run already. Runs of
# words are also timed at SHORT * SCALE, for growth.
RUNS = ("A", "a", " ", "\n", "-", ",", "(")
WORDS = ("AB ", "Abc ", "abc ", "A-B&C ", "Inc. ", "1, ", "12.5% ", "(a) ", "Abc, ", "Abc and ", "Abc Inc. and ")


@dataclass(frozen=True)
class Pattern:
    where: str
    source: str | bytes         # bytes for a pattern over raw document bytes, as SEC's delivery script is matched
    flags: int


def _held(value: Any) -> Iterator[re.Pattern[str]]:
    if isinstance(value, re.Pattern):
        yield value
    elif isinstance(value, (tuple, list, set, frozenset)):
        for item in value:
            yield from _held(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _held(item)


def _flags(node: ast.expr | None) -> int | None:
    """re.I, re.IGNORECASE | re.MULTILINE and the like; None for anything else."""
    if node is None:
        return 0
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "re":
        flag = getattr(re, node.attr, None)
        return int(flag) if isinstance(flag, re.RegexFlag) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flags(node.left), _flags(node.right)
        return None if left is None or right is None else left | right
    return None


def _literals(path: Path, module: str) -> Iterator[Pattern]:
    calls = {"compile", "search", "match", "fullmatch", "finditer", "findall", "sub", "subn", "split"}
    flag_position = {"compile": 1, "search": 2, "match": 2, "fullmatch": 2, "finditer": 2, "findall": 2, "sub": 4, "subn": 4,
                     "split": 3}
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in calls
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "re" and node.args
                and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
            continue
        given = dict((k.arg, k.value) for k in node.keywords)
        position = flag_position[node.func.attr]
        flags = _flags(given.get("flags", node.args[position] if len(node.args) > position else None))
        if flags is not None:
            yield Pattern(f"{module}:{node.lineno}", node.args[0].value, flags)


def patterns(modules: tuple[str, ...] | None = None) -> list[Pattern]:
    """Every distinct pattern of the modules, by default `corpus_modules()`, in a fixed order."""
    found: dict[tuple[str, int], Pattern] = {}
    for module in corpus_modules() if modules is None else modules:
        loaded = importlib.import_module(module)
        for name, value in sorted(vars(loaded).items()):
            if not name.startswith("__"):
                for compiled in _held(value):
                    found.setdefault((compiled.pattern, compiled.flags), Pattern(f"{module}.{name}", compiled.pattern,
                                                                                 compiled.flags))
        for literal in _literals(Path(loaded.__file__), module):
            compiled = re.compile(literal.source, literal.flags)
            found.setdefault((compiled.pattern, compiled.flags), literal)
    return list(found.values())


def text(unit: str, length: int) -> str:
    return (unit * (length // len(unit) + 1))[:length] + "!"


def seconds(compiled: re.Pattern[Any], unit: str, length: int, repeats: int = 3) -> float:
    """Time to scan the adversarial text from every position, as finditer and sub do. The fastest of a few runs, so a pause
    of the machine is not read as slowness. A bytes pattern scans the same text as UTF-8."""
    sample: str | bytes = text(unit, length)
    if isinstance(compiled.pattern, bytes):
        sample = sample.encode("utf-8")
    best = float("inf")
    for _ in range(repeats):
        started = time.perf_counter()
        for _ in compiled.finditer(sample):
            pass
        best = min(best, time.perf_counter() - started)
    return best


def _worker(specs: list[dict[str, Any]], start: int) -> None:
    trials = [(unit, SHORT) for unit in RUNS + WORDS] + [(unit, SHORT * SCALE) for unit in WORDS]
    for index in range(start, len(specs)):
        source = specs[index]["source"]
        compiled = re.compile(source.encode("latin-1") if specs[index].get("bytes") else source, specs[index]["flags"])
        timed: dict[str, list[float]] = {}
        for unit, length in trials:
            # Announced first, so a timeout names the text it hung on.
            print(json.dumps({"trying": unit}), flush=True)
            timed.setdefault(unit, []).append(seconds(compiled, unit, length))
        print(json.dumps({"index": index, "growth": {unit: pair for unit, pair in timed.items() if len(pair) == 2}}), flush=True)


@dataclass(frozen=True)
class Slow:
    pattern: Pattern
    unit: str                   # the repeated text that slowed it
    growth: float | None        # times slower on text SCALE times longer; None when it did not finish

    def __str__(self) -> str:
        how = (f"did not finish in the timeout (catastrophic backtracking?)" if self.growth is None
               else f"{self.growth:.0f} times slower on text {SCALE} times longer")
        return f"{self.pattern.where}: {how}, on repeated {self.unit!r}: {self.pattern.source[:100]!r}"


class _Lines:
    """Lines from a pipe, each waited for at most a timeout. It reads the descriptor itself: a buffered readline can hold a
    line `select` no longer sees, and the wait would then be charged to a pattern the worker has already finished."""

    def __init__(self, fd: int) -> None:
        self.fd, self.pending = fd, b""

    def next(self, timeout: float) -> str | None:
        """The next line; "" at end of file; None if none arrives in time."""
        deadline = time.monotonic() + timeout
        while b"\n" not in self.pending:
            ready, _, _ = select.select([self.fd], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                return None
            chunk = os.read(self.fd, 65536)
            if not chunk:
                return ""
            self.pending += chunk
        line, self.pending = self.pending.split(b"\n", 1)
        return line.decode("utf-8")


def check(found: list[Pattern], timeout: float = TIMEOUT_SECONDS, floor: float = FLOOR_SECONDS) -> list[Slow]:
    """One entry per slow pattern; empty when every pattern is fast."""
    specs = json.dumps([{"source": p.source.decode("latin-1"), "flags": p.flags, "bytes": True} if isinstance(p.source, bytes)
                        else {"source": p.source, "flags": p.flags} for p in found]) + "\n"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, (str(REPO), os.environ.get("PYTHONPATH"))))}
    problems, start = [], 0
    while start < len(found):
        command = [sys.executable, "-c", f"from {WORKER_MODULE} import _worker; import json, sys; "
                   f"_worker(json.loads(sys.stdin.readline()), {start})"]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env) as worker:
            assert worker.stdin is not None and worker.stdout is not None and worker.stderr is not None
            worker.stdin.write(specs.encode("utf-8"))
            worker.stdin.close()
            lines, trying = _Lines(worker.stdout.fileno()), ""
            while start < len(found):
                line = lines.next(timeout)
                if line == "":
                    raise RuntimeError(f"the pattern worker failed: {worker.stderr.read().decode('utf-8', 'replace')[-2000:]}")
                if line is None:
                    worker.kill()
                    problems.append(Slow(found[start], trying, None))
                    start += 1
                    break
                result = json.loads(line)
                if "trying" in result:
                    trying = result["trying"]
                    continue
                for unit, (short, long) in result["growth"].items():
                    if long > floor and long > GROWTH_LIMIT * max(short, 1e-6):
                        problems.append(Slow(found[start], unit, long / max(short, 1e-6)))
                        break
                start += 1
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=float, default=TIMEOUT_SECONDS, help="seconds per pattern (default: %(default)s)")
    args = parser.parse_args(argv)
    found = patterns()
    problems = check(found, args.timeout)
    for problem in problems:
        print(problem)
    print(f"{len(found)} patterns checked; {len(problems)} slow")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
