"""Run one function over many files in worker processes, for the reports of this package."""

from __future__ import annotations

import multiprocessing
from multiprocessing import connection
from typing import Any, Callable, Sequence

DIED = "its worker process died before this file's outcome came back"


def _safely(function: Callable[[str], dict[str, Any]], path: str) -> dict[str, Any]:
    try:
        return function(path)
    except Exception as exc:        # one file's failure is reported and the rest go on
        return {"path": path, "outcome": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _work(link: Any, share: Sequence[str], function: Callable[[str], dict[str, Any]]) -> None:
    for path in share:
        link.send(_safely(function, path))
    link.close()


def run(paths: Sequence[str], jobs: int, function: Callable[[str], dict[str, Any]]) -> list[dict[str, Any]]:
    """Every file's outcome from `function`, in the order of `paths` whatever the number of workers. `function` is named
    at the top of its module, since a worker process finds it by name.

    Each worker is given its share of the files when it starts and sends each outcome back over its own pipe, so nothing
    is shared between workers. A pipe that closes early means its worker died: the files it had not answered for fail,
    and the other workers go on."""
    if jobs <= 1:
        return [_safely(function, path) for path in paths]
    context = multiprocessing.get_context("spawn")
    results: dict[str, dict[str, Any]] = {}
    reading: dict[Any, list[str]] = {}
    for worker in range(jobs):
        share = list(paths[worker::jobs])
        if share:
            ours, theirs = context.Pipe(duplex=False)
            context.Process(target=_work, args=(theirs, share, function), daemon=True).start()
            theirs.close()      # so that the pipe closes when the worker ends
            reading[ours] = share
    while reading:
        for link in connection.wait(list(reading)):
            try:
                result = link.recv()
            except (EOFError, OSError):
                for path in reading.pop(link):
                    results.setdefault(path, {"path": path, "outcome": "failed", "error": DIED})
                link.close()
                continue
            results[result["path"]] = result
    return [results[path] for path in paths]
