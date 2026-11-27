"""Phase 0 prototype of the bitemporal relationship store (PLAN.md, Graph data model). Standard-library SQLite only.

One canonical relationship collects many assertions, each from one document. Documents and assertions are written once:
the database refuses to update or delete them, so a correction or termination is a new assertion. Every derived value
(status, last confirmation, evidence count, exposure) is computed at query time from the assertions whose document was
available by the cutoff, so a historical query cannot see later evidence."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta, timezone
from itertools import groupby
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
MARKET_OPEN = time(9, 30)
# Annual filers confirm a link about once a year, so a link unconfirmed for longer than this is reported as stale.
STALE_AFTER = timedelta(days=456)
# Assumed delay from EDGAR acceptance to our being able to act on a filing.
PIPELINE_LATENCY = timedelta(minutes=30)
KINDS = ("asserts", "terminates", "corrects", "negates", "proposes")

SCHEMA = """
CREATE TABLE relationships (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL, type TEXT NOT NULL, scope TEXT NOT NULL DEFAULT '',
    UNIQUE (source, target, type, scope));
CREATE TABLE documents (
    id TEXT PRIMARY KEY, published_at TEXT NOT NULL, available_at TEXT NOT NULL, ingested_at TEXT NOT NULL,
    availability_observed INTEGER NOT NULL, CHECK (available_at >= published_at));
CREATE TABLE assertions (
    id INTEGER PRIMARY KEY, relationship_id INTEGER NOT NULL REFERENCES relationships(id),
    document_id TEXT NOT NULL REFERENCES documents(id), ordinal INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL CHECK (kind IN ('asserts','terminates','corrects','negates','proposes')),
    valid_from TEXT, valid_to TEXT, exposure TEXT, quote TEXT NOT NULL, supersedes INTEGER REFERENCES assertions(id),
    confidence REAL CHECK (confidence BETWEEN 0 AND 1),
    method TEXT CHECK (method IN ('text','table','xbrl','ex21','llm')), role TEXT, source_status TEXT,
    raw_issuer TEXT, raw_counterparty TEXT, narrative_id TEXT, jurisdiction TEXT, source_check INTEGER CHECK (source_check IN (0, 1)),
    CHECK ((kind = 'corrects') = (supersedes IS NOT NULL)));
CREATE INDEX assertions_relationship ON assertions (relationship_id);
CREATE INDEX documents_available ON documents (available_at);
CREATE TRIGGER documents_fixed_u BEFORE UPDATE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER documents_fixed_d BEFORE DELETE ON documents BEGIN SELECT RAISE(ABORT, 'documents are written once'); END;
CREATE TRIGGER assertions_fixed_u BEFORE UPDATE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
CREATE TRIGGER assertions_fixed_d BEFORE DELETE ON assertions BEGIN SELECT RAISE(ABORT, 'assertions are written once'); END;
"""


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("times must carry a time zone")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def available_from_acceptance(acceptance_utc: str, latency: timedelta = PIPELINE_LATENCY) -> datetime:
    """When a filing can first be acted on, from EDGAR's acceptanceDateTime. Its trailing Z is real UTC: read so, it gives
    all 69 filing dates of the semiconductor corpus under SEC's 5:30 p.m. ET rule, and read as Eastern time only 14."""
    accepted = datetime.fromisoformat(acceptance_utc.replace("Z", "+00:00"))
    return accepted + latency


def next_session_open(available_at: datetime) -> datetime:
    """The first market open strictly after the information is available: a conservative entry time. Weekends are skipped;
    exchange holidays are not, and wait for a trading calendar from the market data."""
    local = available_at.astimezone(EASTERN)
    day = local.date() if local.time() < MARKET_OPEN else local.date() + timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return datetime.combine(day, MARKET_OPEN, EASTERN)


@dataclass(frozen=True)
class State:
    """What was knowable about one relationship at a cutoff."""
    relationship_id: int
    cutoff: str
    status: str                       # unknown, proposed, active, stale, ended or conflicted
    valid_from: str | None = None
    valid_to: str | None = None
    last_confirmed_at: str | None = None
    evidence_count: int = 0
    exposures: tuple[tuple[int, str], ...] = ()
    claims: tuple[int, ...] = field(default=())


@dataclass(frozen=True)
class Provenance:
    """How an assertion was extracted, as the extractor reported it. Stored with the assertion and written once with it;
    `state()` reads only `source_status` to keep historical claims from changing present state."""
    method: str | None = None         # text, table, xbrl, ex21 or llm
    role: str | None = None           # the counterparty's role as extracted: customer, supplier, subsidiary, competitor or partner
    source_status: str | None = None  # the extractor's own status, before mapping to a kind
    raw_issuer: str | None = None
    raw_counterparty: str | None = None
    narrative_id: str | None = None
    jurisdiction: str | None = None
    source_check: bool | None = None


_VISIBLE = ("SELECT a.relationship_id, a.id, a.kind, a.supersedes, a.valid_from, a.valid_to, a.exposure, a.source_status, "
            "d.published_at "
            "FROM assertions a JOIN documents d ON d.id = a.document_id WHERE d.available_at <= ? {} "
            "ORDER BY a.relationship_id, d.published_at, a.ordinal, a.id")


def _derive(relationship_id: int, cutoff: datetime, visible: list[sqlite3.Row]) -> State:
    """The state from one relationship's visible assertions, ordered by publication, then position in the document."""
    at = _iso(cutoff)
    replaced = {row["supersedes"] for row in visible if row["kind"] == "corrects"}
    claims = [row for row in visible if row["id"] not in replaced]
    if not claims:
        return State(relationship_id, at, "unknown")
    # A proposal is never evidence that the link exists, so it decides the status only when nothing else is visible.
    decisive = [row for row in claims if row["kind"] != "proposes"]
    if not decisive:
        return State(relationship_id, at, "proposed", claims=tuple(row["id"] for row in claims))
    positive = [row for row in decisive if row["kind"] in ("asserts", "corrects")]
    confirming = [row for row in positive if row["source_status"] != "past"]
    # A past claim proves that the link existed, but says nothing about its state when the filing became available.
    # Keep it as evidence without letting it refresh, reactivate, or conflict with a present-state claim.
    stateful = [row for row in decisive
                if row["kind"] not in ("asserts", "corrects") or row["source_status"] != "past"]
    latest = stateful[-1] if stateful else None
    last_confirmed = max((row["published_at"] for row in confirming), default=None)
    exposures = tuple((row["id"], row["exposure"]) for row in confirming if row["exposure"])
    common = dict(valid_from=min((r["valid_from"] for r in positive if r["valid_from"]), default=None),
                  last_confirmed_at=last_confirmed, evidence_count=len(positive), exposures=exposures,
                  claims=tuple(row["id"] for row in claims))
    if any(row["kind"] == "negates" for row in stateful) and confirming:
        return State(relationship_id, at, "conflicted", **common)
    if latest is None:
        return State(relationship_id, at, "stale", **common)
    if latest["kind"] == "terminates":
        return State(relationship_id, at, "ended", **{**common, "valid_to": latest["valid_to"]})
    if latest["kind"] == "negates":
        return State(relationship_id, at, "unknown", **common)
    stale = cutoff - datetime.fromisoformat(last_confirmed) > STALE_AFTER
    return State(relationship_id, at, "stale" if stale else "active", **common)


class Store:
    def __init__(self, path: str = ":memory:") -> None:
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'assertions'").fetchone():
            self.db.executescript(SCHEMA)

    def relationship(self, source: str, target: str, type: str, scope: str = "") -> int:
        """The canonical relationship's id, created on first use. Direction is fixed by type: supplies_to runs from
        supplier to customer, owns from parent to subsidiary."""
        self.db.execute("INSERT OR IGNORE INTO relationships (source, target, type, scope) VALUES (?, ?, ?, ?)",
                        (source, target, type, scope))
        return self.db.execute("SELECT id FROM relationships WHERE source = ? AND target = ? AND type = ? AND scope = ?",
                               (source, target, type, scope)).fetchone()[0]

    def document(self, id: str, published_at: datetime, available_at: datetime, ingested_at: datetime,
                 availability_observed: bool) -> None:
        self.db.execute("INSERT INTO documents VALUES (?, ?, ?, ?, ?)",
                        (id, _iso(published_at), _iso(available_at), _iso(ingested_at), int(availability_observed)))

    def assert_(self, relationship_id: int, document_id: str, kind: str, quote: str, *, valid_from: str | None = None,
                valid_to: str | None = None, exposure: str | None = None, supersedes: int | None = None,
                ordinal: int = 0, confidence: float | None = None, provenance: Provenance | None = None) -> int:
        """Write one claim. `ordinal` is its position in the document: of two claims in one document, the higher ordinal
        is read later, so a termination stated after a mention wins; equal ordinals fall back to insertion order."""
        source = provenance or Provenance()
        cursor = self.db.execute(
            "INSERT INTO assertions (relationship_id, document_id, ordinal, kind, valid_from, valid_to, exposure, quote, "
            "supersedes, confidence, method, role, source_status, raw_issuer, raw_counterparty, narrative_id, jurisdiction, "
            "source_check) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (relationship_id, document_id, ordinal, kind, valid_from, valid_to, exposure, quote, supersedes, confidence,
             source.method, source.role, source.source_status, source.raw_issuer, source.raw_counterparty,
             source.narrative_id, source.jurisdiction, None if source.source_check is None else int(source.source_check)))
        return int(cursor.lastrowid)

    def state(self, relationship_id: int, cutoff: datetime) -> State:
        visible = self.db.execute(_VISIBLE.format("AND a.relationship_id = ?"), (_iso(cutoff), relationship_id)).fetchall()
        return _derive(relationship_id, cutoff, visible)

    def snapshot(self, cutoff: datetime) -> list[State]:
        """Every relationship as it was knowable at the cutoff, leaving out those with nothing visible yet. One query; the
        same as `state()` for each relationship."""
        rows = self.db.execute(_VISIBLE.format(""), (_iso(cutoff),))
        states = (_derive(id, cutoff, list(group)) for id, group in groupby(rows, key=lambda row: row["relationship_id"]))
        return [s for s in states if s.status != "unknown" or s.claims]
