"""Shared identity and provenance references for filings and their documents.

The models are pipeline-neutral: two identity scopes (`FilingId`, `DocumentId`), their descriptive records (`FilingRef`,
`DocumentRef`), the byte-owning `Document`, and `SourceRef`, the pointer a result keeps to where it came from. Nothing here
knows a pipeline's roles or output shapes: `role` is an opaque, syntactically validated token, and each pipeline imposes
its own closed role domain. The only product dependency is `errors.LinkgraphError`. Mappings are returned, never
rendered."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .errors import LinkgraphError


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- field domains (design section 6.2)

class _Check:
    """Field-domain validation. Every failure is an LinkgraphError naming the field and the offending value."""

    @staticmethod
    def refuse(field: str, value: object, rule: str) -> LinkgraphError:
        return LinkgraphError(f"{field}: {value!r} is not {rule}")

    @staticmethod
    def cik(value: object) -> None:
        if not (type(value) is str and len(value) == 10 and value.isascii() and value.isdigit()):
            raise _Check.refuse("cik", value, "exactly ten digits")

    @staticmethod
    def accession(value: object) -> None:
        parts = value.split("-") if type(value) is str else []
        if not (len(parts) == 3 and [len(p) for p in parts] == [10, 2, 6]
                and all(p.isascii() and p.isdigit() for p in parts)):
            raise _Check.refuse("accession", value, "the dashed form ##########-##-######")

    @staticmethod
    def digest(value: object) -> None:
        if not (type(value) is str and len(value) == 64 and set(value) <= set("0123456789abcdef")):
            raise _Check.refuse("digest", value, "a SHA-256 digest: 64 lower-case hex characters")

    @staticmethod
    def url(value: object) -> None:
        if type(value) is not str:
            raise _Check.refuse("url", value, "a string")
        try:
            parts = urlsplit(value)
            host, port = parts.hostname, parts.port
        except ValueError:
            raise _Check.refuse("url", value, "a parseable URL") from None
        if parts.scheme != "https":
            raise _Check.refuse("url", value, "an https URL")
        if parts.username is not None or parts.password is not None or port not in (None, 443):
            raise _Check.refuse("url", value, "a URL without credentials or a non-default port")
        if not (host == "sec.gov" or (host or "").endswith(".sec.gov")):
            raise _Check.refuse("url", value, "a URL whose host is sec.gov or a subdomain of sec.gov")

    @staticmethod
    def role(value: object) -> None:
        """Opaque in the shared layer: syntax only. A pipeline imposes its own closed role domain."""
        if not (type(value) is str and value[:1].isascii() and value[:1].islower() and value[:1].isalpha()
                and all(c == "_" or (c.isascii() and (c.isdigit() or (c.isalpha() and c.islower()))) for c in value)):
            raise _Check.refuse("role", value, "a lower-case ASCII token of letters, digits and '_' starting with a letter")

    @staticmethod
    def text(field: str, value: object, empty: bool = False) -> None:
        if type(value) is not str or (not value and not empty):
            raise _Check.refuse(field, value, "a string" if empty else "a non-empty string")

    @staticmethod
    def size(value: object) -> None:
        if value is not None and not (type(value) is int and value >= 0):
            raise _Check.refuse("size", value, "a non-negative byte length or None")

    @staticmethod
    def date(field: str, value: object, empty: bool = False) -> None:
        if empty and value == "":
            return
        parts = value.split("-") if type(value) is str else []
        if not ([len(p) for p in parts] == [4, 2, 2] and all(p.isascii() and p.isdigit() for p in parts)):
            raise _Check.refuse(field, value, "a YYYY-MM-DD date")

    @staticmethod
    def typed(field: str, value: object, kind: type, kind_name: str, optional: bool = False) -> None:
        if not ((optional and value is None) or type(value) is kind):
            raise _Check.refuse(field, value, f"a {kind_name}{' or None' if optional else ''}")


class _Identity:
    """Equality and hashing by each type's own identity tuple (design section 6.2), never by dataclass defaults."""

    __slots__ = ()

    def _identity(self) -> tuple:
        raise NotImplementedError

    def __eq__(self, other: object) -> bool:
        return type(other) is type(self) and other._identity() == self._identity()

    def __hash__(self) -> int:
        return hash(self._identity())


# ---------------------------------------------------------------- the six types

@dataclass(frozen=True, eq=False)
class FilingId(_Identity):
    cik: str
    accession: str

    def __post_init__(self) -> None:
        _Check.cik(self.cik)
        _Check.accession(self.accession)

    def _identity(self) -> tuple:
        return (self.cik, self.accession)

    def to_mapping(self) -> dict:
        return {"cik": self.cik, "accession": self.accession}


@dataclass(frozen=True, eq=False)
class FilingRef(_Identity):
    filing: FilingId
    form: str
    filing_date: str
    report_date: str
    primary_document: str

    def __post_init__(self) -> None:
        _Check.typed("filing", self.filing, FilingId, "FilingId")
        _Check.text("form", self.form)
        _Check.date("filing_date", self.filing_date)
        _Check.date("report_date", self.report_date, empty=True)
        _Check.text("primary_document", self.primary_document, empty=True)

    def _identity(self) -> tuple:
        return (self.filing,)


@dataclass(frozen=True, eq=False)
class DocumentId(_Identity):
    """`digest` is specifically the SHA-256 digest of the document's bytes. Its serialized key stays "sha256": the
    attribute is not spelled `sha256` because that name is core.refs' function, which sources/sec/cache.py imports."""

    url: str
    digest: str

    def __post_init__(self) -> None:
        _Check.url(self.url)
        _Check.digest(self.digest)

    def _identity(self) -> tuple:
        return (self.url, self.digest)

    def to_mapping(self) -> dict:
        return {"url": self.url, "sha256": self.digest}


@dataclass(frozen=True, eq=False)
class DocumentRef(_Identity):
    id: DocumentId
    name: str
    filing: FilingId | None

    def __post_init__(self) -> None:
        _Check.typed("id", self.id, DocumentId, "DocumentId")
        _Check.text("name", self.name)
        _Check.typed("filing", self.filing, FilingId, "FilingId", optional=True)

    def _identity(self) -> tuple:
        return (self.id, self.filing)


@dataclass(frozen=True, eq=False)
class Document(_Identity):
    """The one type that owns bytes. `digest` and `size` are derived from `content`; a supplied `ref` is verified."""

    ref: DocumentRef
    content: bytes

    def __post_init__(self) -> None:
        _Check.typed("ref", self.ref, DocumentRef, "DocumentRef")
        _Check.typed("content", self.content, bytes, "bytes")
        if sha256(self.content) != self.ref.id.digest:
            raise LinkgraphError(f"content: its SHA-256 {sha256(self.content)} is not the ref's {self.ref.id.digest}")

    @classmethod
    def of(cls, url: str, name: str, content: bytes, filing: FilingId | None = None) -> "Document":
        _Check.typed("content", content, bytes, "bytes")
        return cls(DocumentRef(DocumentId(url, sha256(content)), name, filing), content)

    @property
    def digest(self) -> str:
        """The SHA-256 digest of `content`, which the verified ref pins."""
        return self.ref.id.digest

    @property
    def size(self) -> int:
        return len(self.content)

    def _identity(self) -> tuple:
        return (self.ref,)


@dataclass(frozen=True, eq=False)
class SourceRef(_Identity):
    document: DocumentId
    name: str
    role: str
    size: int | None
    filing: FilingId | None

    def __post_init__(self) -> None:
        _Check.typed("document", self.document, DocumentId, "DocumentId")
        _Check.text("name", self.name)
        _Check.role(self.role)
        _Check.size(self.size)
        _Check.typed("filing", self.filing, FilingId, "FilingId", optional=True)

    def _identity(self) -> tuple:
        return (self.document, self.role, self.filing)

    def to_mapping(self) -> dict:
        """The canonical mapping (design section 6.2): identity first, absent optional keys omitted, never null."""
        out: dict = {"document": self.document.to_mapping(), "name": self.name, "role": self.role}
        if self.size is not None:
            out["size"] = self.size
        if self.filing is not None:
            out["filing"] = self.filing.to_mapping()
        return out
