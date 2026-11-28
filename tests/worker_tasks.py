"""Functions for tests of the worker pool. They live in a module of their own because a worker process finds a function by name."""

import os
import time


def double(task: str) -> dict:
    if task == "die":
        os._exit(3)
    if task == "sleep":
        time.sleep(30)
    if task == "raise":
        raise ValueError("no such task")
    return {"path": task, "outcome": "done", "value": task * 2, "worker": os.getpid()}
