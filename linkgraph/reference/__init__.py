"""Reference lists a publisher maintains, read from files fetched once and pinned by digest (`sources.pinned`) in `DATA`.

Each list has a module that fetches it and reads it; a missing file is an error naming the command that fetches it."""

from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
