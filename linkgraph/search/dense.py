"""Optional search by meaning, using the embedding model that won U6. It is the only product module that may use third-party
packages, and it imports them only inside functions, so nothing else in linkgraph ever loads them.

It finds passages and never defines them: every result is an exact passage from documents/passages/. It never reaches the network.
The model comes only from local files at a pinned revision, as safetensors, with no repository code run, and an explicit
install step is the only thing that downloads it. A filing's vectors are stored under its narrative digest, so they cannot
go stale, and stored text is never used: only the numbers are."""

from __future__ import annotations

import importlib.util
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Protocol, Sequence

from ..core.errors import LinkgraphError
from ..sources.sec import cache as _cache
from ..documents.passages import NarrativeBlock
from .bm25 import DEFAULT_SETTINGS, Hit, query_terms

METHOD = "dense_v1"
MODEL = "BAAI/bge-base-en-v1.5"
REVISION = "a5beb1e3e68b9ab74eb54cfd186867f64f240e1a"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "     # from the model's card
MAX_TOKENS = 512
DIMENSIONS = 768
BATCH = 32
SCORE_DIGITS = 6
PACKAGES = ("numpy", "torch", "transformers", "huggingface_hub")
MODEL_FILES = ("model.safetensors", "config.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt", "special_tokens_map.json")
INSTALL = ("Install the packages in linkgraph/requirements-dense.txt, then run: python -c 'from linkgraph.search import dense; dense.install_model()'. "
           "Or use method='bm25', which needs neither.")

_lock = threading.Lock()
_encoder: "Encoder | None" = None


class Encoder(Protocol):
    def __call__(self, texts: Sequence[str], *, query: bool) -> Any: ...


@dataclass(frozen=True)
class DenseResult:
    method: str
    model: str
    revision: str
    searched: int           # every searched passage gets a rank, so there is no count of matches
    index: str              # stored, built, or built_not_saved
    hits: tuple[Hit, ...]


def searchable(passages: Iterable[NarrativeBlock]) -> list[NarrativeBlock]:
    """The same passages BM25 searches."""
    return [p for p in passages if p.text and (DEFAULT_SETTINGS.heading_passages or p.kind != "heading")]


def clean_query(query: str) -> str:
    """Held to BM25's limits, and with control characters as spaces."""
    query_terms(query)
    return " ".join("".join(c if c.isprintable() else " " for c in query).split())


def ranked(scores: Sequence[float], passages: Sequence[NarrativeBlock], *, section: str | None, limit: int) -> tuple[Hit, ...]:
    """Best first. Rounding stops a difference in the last bits from reordering equal scores, which go to the earlier passage."""
    rows = sorted(((round(float(score), SCORE_DIGITS), passage) for score, passage in zip(scores, passages)
                   if section is None or passage.section_key == section), key=lambda row: (-row[0], row[1].index))
    return tuple(Hit(rank, score, passage) for rank, (score, passage) in enumerate(rows[:limit], 1))


def _encoder_from(tokenizer: Any, model: Any) -> Encoder:
    def encode(texts: Sequence[str], *, query: bool) -> Any:
        import numpy
        import torch
        prefix = QUERY_PREFIX if query else ""
        by_length = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        out = numpy.zeros((len(texts), DIMENSIONS), dtype="float32")
        with torch.no_grad():
            for start in range(0, len(texts), BATCH):
                batch = by_length[start:start + BATCH]
                tokens = tokenizer([prefix + texts[i] for i in batch], padding=True, truncation=True, max_length=MAX_TOKENS, return_tensors="pt")
                vectors = model(**tokens).last_hidden_state[:, 0]
                out[batch] = torch.nn.functional.normalize(vectors, dim=1).numpy()
        return out
    return encode


def load_encoder() -> Encoder:
    """The model, from local files only. A missing package or model is refused with the fix, and never downloaded here."""
    global _encoder
    missing = [name for name in PACKAGES if importlib.util.find_spec(name) is None]
    if missing:
        raise LinkgraphError(f"method 'dense' needs optional packages that are not installed: {', '.join(missing)}. {INSTALL}")
    with _lock:
        if _encoder is None:
            from transformers import AutoModel, AutoTokenizer
            try:
                tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION, local_files_only=True, trust_remote_code=False)
                model = AutoModel.from_pretrained(MODEL, revision=REVISION, local_files_only=True, trust_remote_code=False, use_safetensors=True).eval()
            except (OSError, ValueError) as exc:
                raise LinkgraphError(f"method 'dense' could not load {MODEL} at revision {REVISION[:12]}: {exc}. {INSTALL}") from exc
            _encoder = _encoder_from(tokenizer, model)
        return _encoder


def install_model() -> str:
    """The one place a model is downloaded, and only when a person asks. Only the named files of the pinned revision are fetched."""
    if importlib.util.find_spec("huggingface_hub") is None:
        raise LinkgraphError(f"installing the model needs huggingface_hub. {INSTALL}")
    from huggingface_hub import snapshot_download
    return snapshot_download(MODEL, revision=REVISION, allow_patterns=list(MODEL_FILES))


def _store() -> Path:
    return _cache.CACHE_DIR / "dense"


def _path(digest: str) -> Path:
    return _store() / REVISION[:12] / f"{digest}.npy"


def _read_vectors(path: Path, count: int) -> Any:
    """Stored vectors, or None if they are missing or are not what this filing and model would produce the shape of.
    Vectors returned are recorded as used."""
    import numpy
    try:
        vectors = numpy.load(path, allow_pickle=False)
    except (OSError, ValueError, EOFError):
        return None
    if vectors.shape != (count, DIMENSIONS) or vectors.dtype != numpy.float32 or not numpy.isfinite(vectors).all():
        return None
    if not numpy.allclose(numpy.linalg.norm(vectors, axis=1), 1.0, atol=1e-3):
        return None
    _mark_used(path)
    return vectors


def _write_vectors(path: Path, vectors: Any) -> bool:
    import numpy
    temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(temporary, "wb") as handle:
            numpy.save(handle, vectors, allow_pickle=False)
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        return False
    _prune_when_due(_store())
    return True


# Pruning, as the HTTP cache does it, but by when vectors were last used rather than built: a filing searched every
# day keeps its vectors, and one not searched for CACHE_KEEP loses them and rebuilds them if it is searched again.
# Every model revision's folder is looked through, because another checkout pinned to another revision may share the
# store; its own searches keep its vectors.
_MODEL_FOLDER = re.compile(r"[0-9a-f]{12}")
_VECTORS = re.compile(r"[0-9a-f]{64}\.npy")
_TEMPORARY = re.compile(r"[0-9a-f]{64}\.npy\.[0-9a-f]{32}\.tmp")
_pruned_at = float("-inf")      # apart from the HTTP cache's, so that its frequent writes cannot keep this one from its turn


def _mark_used(path: Path) -> None:
    try:
        os.utime(path)
    except OSError:
        pass                    # the search still has its vectors; they may only be rebuilt sooner


def _prune(store: Path) -> int:
    """
    Remove from each model revision's folder in `store` the vectors not used for CACHE_KEEP seconds, and every
    abandoned temporary file. Returns how many files were removed.

    Only names this module writes are removed, never a folder, and a folder that is a link is not looked into. Each
    file's age is read just before it is removed, not when the store is listed, so one read or rewritten while the
    store is looked through is kept. One read or rewritten between that look and the removal is lost, and is rebuilt
    at its next search: a search never gets wrong vectors, because a reader that has opened the file keeps it whole,
    and one that finds it gone builds it again. A file that cannot be inspected or removed is passed over.
    """
    try:
        with os.scandir(store) as listing:
            folders = [Path(entry.path) for entry in listing
                       if _MODEL_FOLDER.fullmatch(entry.name) and entry.is_dir(follow_symlinks=False)]
    except OSError:
        return 0
    removed = 0
    for folder in sorted(folders):
        try:
            with os.scandir(folder) as listing:
                names = sorted(entry.name for entry in listing)
        except OSError:
            continue
        for name in names:
            if _VECTORS.fullmatch(name):
                unused = _cache.CACHE_KEEP
            elif _TEMPORARY.fullmatch(name):
                unused = _cache._TEMPORARY_KEPT
            else:
                continue
            if _cache._unchanged_for(folder / name, unused):
                try:
                    os.unlink(folder / name)
                    removed += 1
                except OSError:
                    pass
    return removed


def _prune_when_due(store: Path) -> None:
    """Prune after a write, at most once a day by all the processes that share the store. A failure to prune never
    fails the write."""
    global _pruned_at
    if _cache.CACHE_KEEP <= 0 or time.monotonic() - _pruned_at < _cache._PRUNE_EVERY:
        return
    _pruned_at = time.monotonic()
    if _cache._claim_pruning(store):
        _prune(store)


def search(passages: Iterable[NarrativeBlock], query: str, *, digest: str, section: str | None = None, limit: int = 10,
           encoder: Encoder | None = None) -> DenseResult:
    """`digest` is the filing's narrative digest, which names its stored vectors. `section` narrows results, not the search."""
    text = clean_query(query)
    encode = encoder if encoder is not None else load_encoder()
    indexed = searchable(passages)
    if not indexed:
        return DenseResult(METHOD, MODEL, REVISION, 0, "built", ())
    path = _path(digest)
    vectors = _read_vectors(path, len(indexed))
    state = "stored"
    if vectors is None:
        vectors = encode([p.text for p in indexed], query=False)
        state = "built" if _write_vectors(path, vectors) else "built_not_saved"
    scores = vectors @ encode([text], query=True)[0]
    return DenseResult(METHOD, MODEL, REVISION, len(indexed), state, ranked(scores.tolist(), indexed, section=section, limit=limit))
