"""The package's error types."""

from __future__ import annotations

class LinkgraphError(RuntimeError):
    """Failure talking to EDGAR or interpreting its output."""


class SecurityError(LinkgraphError):
    """A request or path was rejected by the safety allowlist."""


class CacheIntegrityError(LinkgraphError):
    """A cache entry is not provably the bytes originally committed; it is never served."""


class SecWaitError(LinkgraphError):
    """SEC is not answering a request now, and the wait for it is longer than the caller allowed (sources.sec.transport.patience).
    `retry_after` is how many seconds SEC asked for, or the retry that was due, rounded up."""

    def __init__(self, message: str, retry_after: float) -> None:
        super().__init__(message)
        self.retry_after = retry_after
