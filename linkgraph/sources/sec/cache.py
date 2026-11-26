"""HTTP response cache for SEC requests.

The cache owns its import-time configuration (CACHE_DIR, CACHE_TTL) and the integrity-checked reader and writer. The
transport reads all of it through this module object (`_cache.<name>`), so patching `sources.sec.cache.<name>` takes
effect exactly as patching `core.<name>` did (design section 4, edit 2)."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import time
import uuid
from pathlib import Path

from ...core.errors import CacheIntegrityError
from ...core.refs import sha256

CACHE_DIR = Path(os.environ.get("LINKGRAPH_CACHE", Path.home() / ".cache" / "linkgraph"))
CACHE_TTL = int(os.environ.get("LINKGRAPH_CACHE_TTL", 24 * 3600))

# How long a response stays on disk after it was last fetched, in seconds. A response older than CACHE_TTL is never
# served again, only replaced if its URL is asked for again, so without this the cache would hold one file for every
# URL ever read, about 1 MB each. 0 keeps everything. Dense vectors not used for as long are removed too
# (search/dense.py).
CACHE_KEEP = int(os.environ.get("LINKGRAPH_CACHE_KEEP", 30 * 24 * 3600))


def _cache_path(url: str) -> Path:
    return CACHE_DIR / "http" / (hashlib.sha1(url.encode()).hexdigest() + ".bin")


# Stage 6 (S6-F1..F3): cache integrity. Each body <sha1-url>.bin has a sidecar
# <sha1-url>.sha256 holding one line, "sha256 <64 lowercase hex> <byte length>\n",
# computed over the decoded response bytes the body stores. A body is served
# only when the sidecar verifies it. This detects accidental or local
# corruption (disk error, sync tool, manual edit, truncation); it does not
# authenticate SEC content against anyone able to rewrite both files. Link
# handling protects the leaf entries only; the platform scope and the
# parent-directory policy are stated at _read_regular_file.
_INTEGRITY_SUFFIX = ".sha256"
_INTEGRITY_LINE = re.compile(rb"sha256 ([0-9a-f]{64}) (0|[1-9][0-9]{0,18})\n")
_INTEGRITY_MAX_BYTES = 128


def _integrity_path(body: Path) -> Path:
    return body.with_suffix(_INTEGRITY_SUFFIX)


def _integrity_record(raw: bytes) -> bytes:
    return f"sha256 {sha256(raw)} {len(raw)}\n".encode("ascii")


_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)     # 0: the platform has no native no-follow open


def _read_regular_file(path: Path, limit: int | None = None) -> bytes:
    """
    The bytes of the regular file at `path` itself; OSError for anything else:
    missing, directory, FIFO, unreadable, or a leaf symbolic link already
    present when the path is inspected (a link substituted after that: below).

    lstat must show a regular file; the path is opened read-only with
    O_NONBLOCK (a FIFO swapped in cannot block) and O_NOFOLLOW where the
    platform provides it; fstat on the descriptor must then show a regular
    file with the device and inode the lstat saw.

    With native O_NOFOLLOW, the open itself atomically refuses a leaf link,
    including one swapped in after the lstat, and the descriptor is then
    validated. Without it (_O_NOFOLLOW == 0), a pre-existing leaf link is
    refused by the lstat and a descriptor of another file or type is refused
    by the fstat, but a link swapped in between lstat and open that reaches
    the very inode inspected is followed: that concurrent namespace
    replacement is outside the guarantee, which is not atomic there. Another
    lstat would not close that window.

    Only the leaf entry is protected. The cache root and its parent
    directories (LINKGRAPH_CACHE, http/) are trusted configuration and may be
    links. This is not confinement against concurrent replacement of a parent
    directory, nor against hard links.
    """
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode):
        raise OSError(f"not a regular file: {path}")
    flags = os.O_RDONLY | _O_NOFOLLOW | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with open(os.open(path, flags), "rb") as fh:
        after = os.fstat(fh.fileno())
        if not stat.S_ISREG(after.st_mode) or (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
            raise OSError(f"not the file inspected: {path}")
        return fh.read() if limit is None else fh.read(limit + 1)


def _read_verified_cache(body: Path) -> bytes:
    """
    The bytes of the cache entry at `body`, only if its integrity metadata
    proves they are the bytes originally committed. Every other state raises
    CacheIntegrityError, never a raw OSError: missing, unreadable or non-regular
    body; missing, unreadable, non-regular or malformed metadata; a leaf
    symbolic link already present at either path, whatever it points to and
    whether or not its target would verify (a link substituted concurrently is
    refused atomically only with native O_NOFOLLOW; without it, one reaching
    the very inode inspected is outside the guarantee: see _read_regular_file);
    a length or
    SHA-256 mismatch (truncation, zero bytes, any changed byte, a body and
    metadata from different commits). A legacy entry, written before the
    sidecar existed, has no metadata and is therefore not trusted.

    The single shared reader, used by transport._http_get. A
    valid digest proves only "these are the bytes stored"; format validation
    (JSON decoding, XML well-formedness) stays with the caller.
    """
    try:
        data = _read_regular_file(body)
    except OSError as exc:
        raise CacheIntegrityError(f"cache body unusable: {exc}") from None
    try:
        meta = _read_regular_file(_integrity_path(body), _INTEGRITY_MAX_BYTES)
    except FileNotFoundError:
        raise CacheIntegrityError(f"no integrity metadata for cache entry {body.name}") from None
    except OSError as exc:
        raise CacheIntegrityError(f"integrity metadata unusable: {exc}") from None
    m = _INTEGRITY_LINE.fullmatch(meta)
    if m is None:
        raise CacheIntegrityError(f"malformed integrity metadata for cache entry {body.name}")
    if int(m.group(2)) != len(data) or m.group(1).decode("ascii") != sha256(data):
        raise CacheIntegrityError(f"cache entry {body.name} does not match its recorded SHA-256")
    return data


def _read_fresh_cache(body: Path) -> bytes | None:
    """
    Verified bytes of a fresh entry, or None for a miss. The TTL test is the
    unchanged single-TTL rule on the body's mtime. An entry that fails
    verification is a miss and is left in place: the next successful commit
    replaces it, and until then it is never served.
    """
    try:
        mtime = os.lstat(body).st_mtime         # never follows a link; a link then fails verification
    except OSError:
        return None
    if not (time.time() - mtime) < CACHE_TTL:
        return None
    try:
        return _read_verified_cache(body)
    except CacheIntegrityError:
        return None


def _replace_atomically(final: Path, data: bytes) -> None:
    """
    Write to a uniquely named temporary file in the same directory, flush,
    fsync, then os.replace over the final path. A reader sees either the
    previous complete file or the complete new one, never a fragment; on
    failure the final path is untouched and the temporary file is removed.
    An empty directory at the final path (never written by this package) is
    removed first so it can be replaced; anything else that cannot be replaced
    fails as OSError.
    """
    try:
        if stat.S_ISDIR(os.lstat(final).st_mode):
            os.rmdir(final)
    except OSError:
        pass
    tmp = final.with_name(f".{final.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, final)
    finally:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass


def _commit_cache(final: Path, raw: bytes) -> None:
    """
    Atomic cache commit of the body, then of its integrity metadata. The two
    replacements are not one transaction and need not be: a crash between them
    leaves a body whose metadata is absent or describes other bytes, which
    _read_verified_cache rejects, so the next read is a miss and refetches.
    """
    final.parent.mkdir(parents=True, exist_ok=True)
    _replace_atomically(final, raw)
    _replace_atomically(_integrity_path(final), _integrity_record(raw))
    _prune_when_due(final.parent)


def _invalidate_cache(url: str) -> None:
    body = _cache_path(url)
    for p in (body, _integrity_path(body)):
        try:
            p.unlink()
        except OSError:
            pass


# Pruning. Only names this module writes are ever removed: a body, its integrity record, and the temporary file a
# write goes through, which a process killed in the middle of one leaves behind.
_BODY = re.compile(r"[0-9a-f]{40}\.bin")
_RECORD = re.compile(r"[0-9a-f]{40}\.sha256")
_TEMPORARY = re.compile(r"\.[0-9a-f]{40}\.(?:bin|sha256)\.[0-9]+\.[0-9a-f]{32}\.tmp")
_TEMPORARY_KEPT = 3600          # seconds: no write takes this long, so an older temporary file belongs to no one
_PRUNE_EVERY = 24 * 3600        # seconds between two prunings of one cache
_PRUNE_STAMP = ".pruned"        # an empty file in the cache: its age is the time since the last pruning, by any process
_pruned_at = float("-inf")      # when this process last looked at the stamp, by time.monotonic()


def _unchanged_for(path: str | Path, seconds: float) -> bool:
    """Whether the entry at `path` itself, not what a link there points to, is not a directory and was last modified
    more than `seconds` ago. False for an entry that cannot be inspected."""
    try:
        found = os.lstat(path)
    except OSError:
        return False
    return not stat.S_ISDIR(found.st_mode) and time.time() - found.st_mtime > seconds


def _prune(directory: Path) -> int:
    """
    Remove from `directory` every entry last fetched more than CACHE_KEEP seconds ago, and every abandoned temporary
    file. Returns how many files were removed.

    An entry's age is its body's, as it is for CACHE_TTL, and its integrity record goes with it whatever the record's
    own age. Nothing that could still be served is removed: the limit is never below CACHE_TTL. A record with no body
    goes by its own age. Links are not followed: a link under one of these names is removed itself, a directory is
    left alone. A file that cannot be inspected or removed is passed over, and so is one another process removes or
    replaces meanwhile: whatever happens here, a reader finds a whole entry or none, and none is a miss.
    """
    keep = max(CACHE_KEEP, CACHE_TTL)
    try:
        with os.scandir(directory) as listing:
            names = {entry.name for entry in listing}
    except OSError:
        return 0

    def older_than(name: str, seconds: float) -> bool:
        return _unchanged_for(os.path.join(directory, name), seconds)

    doomed: list[str] = []
    for name in sorted(names):
        if _BODY.fullmatch(name) and older_than(name, keep):
            doomed += [name[:-len(".bin")] + _INTEGRITY_SUFFIX, name]        # the record first: a body without one is never served
        elif _RECORD.fullmatch(name) and name[:-len(_INTEGRITY_SUFFIX)] + ".bin" not in names and older_than(name, keep):
            doomed.append(name)
        elif _TEMPORARY.fullmatch(name) and older_than(name, _TEMPORARY_KEPT):
            doomed.append(name)
    removed = 0
    for name in doomed:
        try:
            os.unlink(os.path.join(directory, name))
            removed += 1
        except OSError:
            pass
    return removed


def _prune_when_due(directory: Path) -> None:
    """Prune after a write, if the cache has not been pruned for a day. Listing the directory costs about 30 ms for
    each 1,000 entries, so it is not done at every write, nor once by every process: a command run many times a day
    shares the stamp. A failure to prune never fails the write."""
    global _pruned_at
    if CACHE_KEEP <= 0 or time.monotonic() - _pruned_at < _PRUNE_EVERY:
        return
    _pruned_at = time.monotonic()
    if _claim_pruning(directory):
        _prune(directory)


def _claim_pruning(directory: Path) -> bool:
    """True when no process has pruned `directory` for _PRUNE_EVERY, after stamping it so that the others do not prune
    it now too. False when it was pruned recently or cannot be stamped."""
    stamp = directory / _PRUNE_STAMP
    try:
        if time.time() - os.lstat(stamp).st_mtime < _PRUNE_EVERY:
            return False
    except OSError:
        pass                    # never pruned
    try:
        _replace_atomically(stamp, b"")         # before the work, so that processes writing at the same moment do not all do it
    except OSError:
        return False            # a directory that cannot be written to cannot be pruned either
    return True


# ---------------------------------------------------------------- for an application built on the tools
# What an application may ask the cache about one URL. These are the supported way in: the names above that start
# with an underscore belong to the transport and may change.


def cached_age(url: str) -> float:
    """Seconds since `url` was last fetched into the cache, or infinity if it is not there."""
    try:
        return time.time() - os.lstat(_cache_path(url)).st_mtime
    except OSError:
        return float("inf")


def read_cached(url: str) -> bytes | None:
    """The cached response for `url`, or None if there is none that is whole and still within CACHE_TTL."""
    return _read_fresh_cache(_cache_path(url))


def forget_cached(url: str) -> None:
    """Drop the cached response for `url`, so that the next request for it goes to SEC."""
    _invalidate_cache(url)
