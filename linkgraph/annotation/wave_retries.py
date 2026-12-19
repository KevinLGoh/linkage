"""Retries and token accounting shared by the wave's model stages."""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from threading import Lock
from typing import Any

from ..llm.model import ERROR, ModelError, ModelTurn, Tokens

RETRY_DELAYS = (2, 6)


class TokenLedger:
    """Checkpoint the token usage the provider reports for every returned model request."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = Lock()
        if path.exists() and path.stat().st_size:
            with path.open("rb") as source:
                source.seek(-1, os.SEEK_END)
                incomplete = source.read() != b"\n"
            if incomplete:
                with path.open("a") as out:
                    out.write("\n")

    def record(self, stage: str, tokens: Tokens) -> None:
        row = json.dumps({"stage": stage, **vars(tokens)}) + "\n"
        with self.lock, self.path.open("a", encoding="utf-8") as out:
            out.write(row)

    def report(self) -> dict:
        totals = defaultdict(Counter)
        if self.path.exists():
            with self.path.open() as source:
                for line in source:
                    try:
                        record = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    stage = totals[record.pop("stage")]
                    stage.update(record)
                    stage["requests"] += 1
        total = sum(totals.values(), Counter())
        return {"stages": {key: dict(value) for key, value in totals.items()}, "total": dict(total),
                "input_tokens": total["input"] + total["cache_read"] + total["cache_write"]}


class RetryClient:
    """Retry transient model errors within a batch, leaving an exhausted batch unanswered."""

    def __init__(self, client: Any, ledger: TokenLedger | None = None):
        self.client = client
        self.ledger = ledger
        self.stage = "model"

    def turn(self, request: Any, callbacks: Any) -> ModelTurn:
        for delay in (*RETRY_DELAYS, None):
            try:
                turn = self.client.turn(request, callbacks)
                if self.ledger is not None:
                    self.ledger.record(self.stage, turn.tokens)
                return turn
            except ModelError as error:
                if error.kind not in ("unreachable", "busy"):
                    raise
                if delay is None:
                    print("Model batch still unreachable; leaving it unanswered.", file=sys.stderr, flush=True)
                    return ModelTurn("", [], ERROR, Tokens())
                wait = max(delay, error.retry_after or 0)
                print(f"Model connection dropped. Retrying in {wait:g}s.", file=sys.stderr, flush=True)
                time.sleep(wait)
        raise AssertionError("unreachable")


def retry_stage(action: Any, name: str) -> None:
    for delay in (*RETRY_DELAYS, None):
        if action() == 0:
            return
        if delay is not None:
            print(f"{name}: retrying in {delay}s from saved checkpoints.", flush=True)
            time.sleep(delay)
    raise SystemExit(f"{name} still has outstanding work. Rerun to resume.")
