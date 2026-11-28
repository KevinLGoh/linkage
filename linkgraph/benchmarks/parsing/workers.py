"""Run one function over many tasks in worker processes, for the reports of this package.

Each worker is handed one task at a time over its own pipe, so when a pipe closes the task lost is known: it alone fails,
a new worker takes the place and the rest go on. A task still running after the time limit fails the same way, and its
worker is stopped. edgartools has no time limit of its own, and a worker can die outright on a document nested too deep
for the interpreter, so a plain pool would wait for ever."""

from __future__ import annotations

import multiprocessing
import time
from multiprocessing import connection
from typing import Any, Callable, Sequence

DIED = "its worker process died before this task's outcome came back"
Function = Callable[[str], dict[str, Any]]


def _safely(function: Function, task: str) -> dict[str, Any]:
    try:
        return function(task)
    except Exception as exc:        # one task's failure is reported and the rest go on
        return {"path": task, "outcome": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def _work(link: Any, function: Function) -> None:
    for task in iter(link.recv, None):
        link.send(_safely(function, task))


def run(tasks: Sequence[str], jobs: int, function: Function, limit: float | None = None) -> list[dict[str, Any]]:
    """Every task's outcome from `function`, in the order of `tasks` whatever the number of workers. `function` is named
    at the top of its module, since a worker process finds it by name, and returns a mapping with the task under "path".
    `limit` is the seconds one task may take; with a limit, even one job runs in a worker, so that it can be stopped."""
    if jobs <= 1 and limit is None:
        return [_safely(function, task) for task in tasks]
    context = multiprocessing.get_context("spawn")
    waiting = list(reversed(tasks))
    reading: dict[Any, tuple[Any, str, float]] = {}     # the parent's end of each pipe: its worker, its task, when handed
    results: dict[str, dict[str, Any]] = {}

    def hand(link: Any, worker: Any) -> None:
        task = waiting.pop() if waiting else None
        link.send(task)
        if task is None:
            link.close()
        else:
            reading[link] = (worker, task, time.monotonic())

    def start() -> None:
        ours, theirs = context.Pipe()
        worker = context.Process(target=_work, args=(theirs, function), daemon=True)
        worker.start()
        theirs.close()          # so that the pipe closes when the worker dies
        hand(ours, worker)

    try:
        for _ in range(max(1, min(jobs, len(tasks)))):
            start()
        while reading:
            ready = connection.wait(list(reading), timeout=1 if limit is not None else None)
            for link, (worker, task, since) in list(reading.items()):
                if limit is not None and link not in ready and time.monotonic() - since > limit:
                    del reading[link]
                    worker.terminate()
                    link.close()
                    results[task] = {"path": task, "outcome": "failed", "error": f"not finished within {limit:.0f} seconds, so its worker was stopped"}
                    if waiting:
                        start()
            for link in ready:
                worker, task, _ = reading.pop(link)
                try:
                    results[task] = link.recv()
                except (EOFError, OSError):
                    link.close()
                    results[task] = {"path": task, "outcome": "failed", "error": DIED}
                    if waiting:
                        start()
                    continue
                hand(link, worker)
    finally:
        for worker, *_ in reading.values():
            worker.terminate()
    return [results[task] for task in tasks]
