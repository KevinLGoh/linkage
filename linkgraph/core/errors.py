"""The package's error types."""

from __future__ import annotations

class LinkgraphError(RuntimeError):
    """Failure talking to EDGAR or interpreting its output."""


class SecurityError(LinkgraphError):
    """A request or path was rejected by the safety allowlist."""


class CacheIntegrityError(LinkgraphError):
    """A cache entry is not provably the bytes originally committed; it is never served."""
