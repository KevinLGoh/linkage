"""Phase 0 prototype of the bitemporal relationship store (PLAN.md, Graph data model). Standard-library SQLite only.

One canonical relationship collects many assertions, each from one document. Documents and assertions are written once:
the database refuses to update or delete them, so a correction or termination is a new assertion. Every derived value
(status, last confirmation, evidence count, exposure) is computed at query time from the assertions whose document was
available by the cutoff, so a historical query cannot see later evidence. Check outcomes and what extracted each document's
links sit in tables of their own, also written once; no query of state reads them unless asked to filter by a stored
semantic check run (`semantic`)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import groupby
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from ..core.errors import LinkgraphError

EASTERN = ZoneInfo("America/New_York")
# An annual filer's next 10-K is due within about 15 months of its last: a year, plus the longest filing deadline (90 days
# after the fiscal year-end), plus slack. A link unconfirmed for longer than this is reported as stale, and a registrant
# whose last 10-K is this close to the newest one seen is taken to be still filing (`master.STILL_FILING_WITHIN`).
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

CHECKS = ("source", "semantic", "entity", "temporal")
OUTCOMES = ("pass", "fail", "not_checked")
RECORDED = ("extraction", "load")

# Tables added after SCHEMA. A graph built before them lacks them, so a writer creates them when it first writes and every
# reader treats an absent table as nothing stored. Each statement runs on its own, inside the caller's transaction.
CHECK_TABLES = (
    "CREATE TABLE IF NOT EXISTS check_outcomes ("
    " id INTEGER PRIMARY KEY, assertion_id INTEGER NOT NULL REFERENCES assertions(id),"
    " check_name TEXT NOT NULL CHECK (check_name IN ('source','semantic','entity','temporal')), ruleset TEXT NOT NULL,"
    " outcome TEXT NOT NULL CHECK (outcome IN ('pass','fail','not_checked')), reasons TEXT NOT NULL,"
    " model TEXT, prompt_version TEXT, inputs_sha256 TEXT, checked_at TEXT NOT NULL,"
    " CHECK (CASE WHEN check_name = 'semantic' THEN model IS NOT NULL AND prompt_version IS NOT NULL"
    " ELSE model IS NULL AND prompt_version IS NULL END))",
    "CREATE UNIQUE INDEX IF NOT EXISTS check_outcomes_once ON check_outcomes"
    " (assertion_id, check_name, ruleset, coalesce(model, ''), coalesce(prompt_version, ''))",
    "CREATE TRIGGER IF NOT EXISTS check_outcomes_fixed_u BEFORE UPDATE ON check_outcomes"
    " BEGIN SELECT RAISE(ABORT, 'check outcomes are written once'); END",
    "CREATE TRIGGER IF NOT EXISTS check_outcomes_fixed_d BEFORE DELETE ON check_outcomes"
    " BEGIN SELECT RAISE(ABORT, 'check outcomes are written once'); END",
)
EXTRACTION_TABLES = (
    "CREATE TABLE IF NOT EXISTS document_extractions ("
    " document_id TEXT PRIMARY KEY REFERENCES documents(id), extractor TEXT, rules_sha256 TEXT, code_tag TEXT,"
    " recorded TEXT NOT NULL CHECK (recorded IN ('extraction','load')), links_sha256 TEXT, recorded_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS assertion_models ("
    " assertion_id INTEGER PRIMARY KEY REFERENCES assertions(id), model TEXT, prompt_version TEXT,"
    " CHECK (model IS NOT NULL OR prompt_version IS NOT NULL))",
    "CREATE TRIGGER IF NOT EXISTS document_extractions_fixed_u BEFORE UPDATE ON document_extractions"
    " BEGIN SELECT RAISE(ABORT, 'extraction identity is written once'); END",
    "CREATE TRIGGER IF NOT EXISTS document_extractions_fixed_d BEFORE DELETE ON document_extractions"
    " BEGIN SELECT RAISE(ABORT, 'extraction identity is written once'); END",
    "CREATE TRIGGER IF NOT EXISTS assertion_models_fixed_u BEFORE UPDATE ON assertion_models"
    " BEGIN SELECT RAISE(ABORT, 'extraction identity is written once'); END",
    "CREATE TRIGGER IF NOT EXISTS assertion_models_fixed_d BEFORE DELETE ON assertion_models"
    " BEGIN SELECT RAISE(ABORT, 'extraction identity is written once'); END",
)


# The `name:` node an assertion's counterparty took on its filing date, kept where the load joined that node into another
# (`load.lei_nodes`), so whatever reads a name from a node can still read the one the filing gave.
NAME_TABLES = (
    "CREATE TABLE IF NOT EXISTS assertion_names ("
    " assertion_id INTEGER PRIMARY KEY REFERENCES assertions(id), name TEXT NOT NULL)",
    "CREATE TRIGGER IF NOT EXISTS assertion_names_fixed_u BEFORE UPDATE ON assertion_names"
    " BEGIN SELECT RAISE(ABORT, 'assertion names are written once'); END",
    "CREATE TRIGGER IF NOT EXISTS assertion_names_fixed_d BEFORE DELETE ON assertion_names"
    " BEGIN SELECT RAISE(ABORT, 'assertion names are written once'); END",
)

# The business name a name_entities run gave each assertion's counterparty, which its filing may only abbreviate or misspell.
FIRM_TABLES = (
    "CREATE TABLE IF NOT EXISTS assertion_firms ("
    " assertion_id INTEGER PRIMARY KEY REFERENCES assertions(id), name TEXT NOT NULL)",
    "CREATE TRIGGER IF NOT EXISTS assertion_firms_fixed_u BEFORE UPDATE ON assertion_firms"
    " BEGIN SELECT RAISE(ABORT, 'assertion firms are written once'); END",
    "CREATE TRIGGER IF NOT EXISTS assertion_firms_fixed_d BEFORE DELETE ON assertion_firms"
    " BEGIN SELECT RAISE(ABORT, 'assertion firms are written once'); END",
)

# The LEIs the business names given to a node's links matched in GLEIF's register, so its owner can be looked up there.
LEI_TABLES = ("CREATE TABLE IF NOT EXISTS node_leis (node TEXT NOT NULL, lei TEXT NOT NULL, PRIMARY KEY (node, lei))",)

# The name node of a joined firm's legal name today, among those its assertions keep in `assertion_names`.
CURRENT_NAME_TABLES = ("CREATE TABLE IF NOT EXISTS current_names (node TEXT PRIMARY KEY, name TEXT NOT NULL)",)

# First words that begin several listed firms' names, so that one alone, "Atlas", does not say which firm is meant.
SHARED_WORD_TABLES = ("CREATE TABLE IF NOT EXISTS shared_words (word TEXT PRIMARY KEY)",)


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        raise ValueError("times must carry a time zone")
    return moment.astimezone(timezone.utc).isoformat(timespec="seconds")


def available_from_acceptance(acceptance_utc: str, latency: timedelta = PIPELINE_LATENCY) -> datetime:
    """When a filing can first be acted on, from EDGAR's acceptanceDateTime. Its trailing Z is real UTC: read so, it gives
    all 69 filing dates of the semiconductor corpus under SEC's 5:30 p.m. ET rule, and read as Eastern time only 14."""
    accepted = datetime.fromisoformat(acceptance_utc.replace("Z", "+00:00"))
    return accepted + latency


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


@dataclass(frozen=True)
class CheckOutcome:
    """One check's outcome for one assertion under one ruleset, written once. A later ruleset of the same check adds
    outcomes beside the earlier ones and replaces none. The last three fields are read from the assertion, never written."""
    assertion_id: int
    check: str                        # source, semantic, entity or temporal
    ruleset: str
    outcome: str                      # pass, fail or not_checked
    reasons: tuple[str, ...]
    model: str | None = None          # the semantic check's model and prompt version; no other check has them
    prompt_version: str | None = None
    inputs_sha256: str | None = None  # what the check read besides the graph, such as the entity check's dated names
    checked_at: str = ""
    relationship_id: int | None = None
    document_id: str | None = None
    available_at: str | None = None


@dataclass(frozen=True)
class Extraction:
    """What extracted one document's links. `recorded` says where each value came from: the link file, written when the
    links were extracted, or the loader, which can say only what was present when it loaded them, not what ran."""
    extractor: str | None = None      # rules, or an arm of extract/arm_tags.py; None when nothing says
    rules_sha256: str | None = None   # SHA-256 of the retired rules' file, when the link file recorded it
    code_tag: str | None = None       # the arm's code tag from extract/arm_tags.py; the rules extractor has none
    recorded: str = "load"            # extraction or load
    links_sha256: str | None = None   # SHA-256 of the link file loaded; None when the links came from no file


# The customers and suppliers a filing reports without naming ("Distributor A", "our largest customer"). They make no node
# or edge, since nothing says which firm each is, but the filer's record keeps them. A row with a model and prompt version
# comes from that semantic check run; one without, from the filing's own XBRL tags.
UNNAMED_TABLES = (
    "CREATE TABLE IF NOT EXISTS unnamed_counterparties ("
    " id INTEGER PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id), issuer TEXT NOT NULL, role TEXT NOT NULL,"
    " label TEXT NOT NULL, method TEXT NOT NULL, exposure TEXT, quote TEXT NOT NULL, model TEXT, prompt_version TEXT,"
    " CHECK ((model IS NULL) = (prompt_version IS NULL)))",
    "CREATE TRIGGER IF NOT EXISTS unnamed_counterparties_fixed_u BEFORE UPDATE ON unnamed_counterparties"
    " BEGIN SELECT RAISE(ABORT, 'unnamed counterparties are written once'); END",
    "CREATE TRIGGER IF NOT EXISTS unnamed_counterparties_fixed_d BEFORE DELETE ON unnamed_counterparties"
    " BEGIN SELECT RAISE(ABORT, 'unnamed counterparties are written once'); END",
)


@dataclass(frozen=True)
class Unnamed:
    document_id: str
    issuer: str
    role: str
    label: str
    method: str
    quote: str
    exposure: str | None = None
    model: str | None = None
    prompt_version: str | None = None


def read_unnamed(db: sqlite3.Connection, semantic: "Semantic | None" = None) -> list[Unnamed]:
    """Every unnamed counterparty from the filings' own tags, and those `semantic`'s run found; none for a graph without the
    table."""
    if not has_table(db, "unnamed_counterparties"):
        return []
    rows = db.execute("SELECT document_id, issuer, role, label, method, quote, exposure, model, prompt_version "
                      "FROM unnamed_counterparties ORDER BY id").fetchall()
    return [Unnamed(*row) for row in rows if row[7] is None or (semantic is not None and (row[7], row[8]) == tuple(semantic))]


def has_table(db: sqlite3.Connection, name: str) -> bool:
    return db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _create(db: sqlite3.Connection, statements: tuple[str, ...]) -> None:
    for statement in statements:
        db.execute(statement)


def write_check_outcomes(db: sqlite3.Connection, outcomes: Iterable[CheckOutcome]) -> int:
    """Write outcomes in the caller's transaction, creating the table if absent; the caller commits. Returns how many.

    Raises:
        ValueError: the graph already holds outcomes of one of these checks under the same ruleset (and, for the semantic
            check, model and prompt version), so a rerun never adds to or mixes with an earlier run."""
    rows = list(outcomes)
    _create(db, CHECK_TABLES)
    for check, ruleset, model, prompt in sorted({(o.check, o.ruleset, o.model or "", o.prompt_version or "") for o in rows}):
        if db.execute("SELECT 1 FROM check_outcomes WHERE check_name = ? AND ruleset = ? AND coalesce(model, '') = ? "
                      "AND coalesce(prompt_version, '') = ? LIMIT 1", (check, ruleset, model, prompt)).fetchone():
            raise ValueError(f"{check} outcomes of ruleset {ruleset} are already stored; they are written once")
    db.executemany(
        "INSERT INTO check_outcomes (assertion_id, check_name, ruleset, outcome, reasons, model, prompt_version, "
        "inputs_sha256, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(o.assertion_id, o.check, o.ruleset, o.outcome, json.dumps(list(o.reasons)), o.model, o.prompt_version,
          o.inputs_sha256, o.checked_at) for o in rows])
    return len(rows)


def read_check_outcomes(db: sqlite3.Connection, cutoff: datetime, *, assertion_id: int | None = None,
                        relationship_id: int | None = None) -> list[CheckOutcome]:
    """The stored outcomes of one assertion, or of every assertion of one relationship, whose document was available by
    the cutoff: an outcome is seen exactly when its assertion is. When it was checked is not filtered on. Empty for a
    graph without the table.

    Raises:
        ValueError: not exactly one of `assertion_id` and `relationship_id` is given."""
    if (assertion_id is None) == (relationship_id is None):
        raise ValueError("name one assertion or one relationship")
    if not has_table(db, "check_outcomes"):
        return []
    rows = db.execute(
        "SELECT c.assertion_id, c.check_name, c.ruleset, c.outcome, c.reasons, c.model, c.prompt_version, c.inputs_sha256, "
        "c.checked_at, a.relationship_id, a.document_id, d.available_at FROM check_outcomes c "
        "JOIN assertions a ON a.id = c.assertion_id JOIN documents d ON d.id = a.document_id "
        f"WHERE d.available_at <= ? AND {'a.id' if assertion_id is not None else 'a.relationship_id'} = ? "
        "ORDER BY c.assertion_id, c.check_name, c.ruleset, c.id",
        (_iso(cutoff), assertion_id if assertion_id is not None else relationship_id)).fetchall()
    return [CheckOutcome(r[0], r[1], r[2], r[3], tuple(json.loads(r[4])), *r[5:]) for r in rows]


def extraction_identity(db: sqlite3.Connection) -> dict[str, Any] | None:
    """What the graph stores about how its links were extracted: each distinct identity with its number of documents, the
    documents with none, and the models and prompt versions LLM links carried. None when the graph has no such table,
    because it was built before extraction identity was stored."""
    if not has_table(db, "document_extractions"):
        return None
    identities = [dict(zip(("extractor", "rules_sha256", "code_tag", "recorded", "links_sha256", "documents"), row))
                  for row in db.execute("SELECT extractor, rules_sha256, code_tag, recorded, links_sha256, COUNT(*) "
                                        "FROM document_extractions GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 2, 3, 4, 5")]
    documents = db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    without = db.execute("SELECT COUNT(*) FROM documents d LEFT JOIN document_extractions e ON e.document_id = d.id "
                         "WHERE e.document_id IS NULL").fetchone()[0]
    llm = db.execute("SELECT COUNT(*) FROM assertions WHERE method = 'llm'").fetchone()[0]
    models, unmodelled = [], llm
    if has_table(db, "assertion_models"):
        models = [dict(zip(("model", "prompt_version", "assertions"), row))
                  for row in db.execute("SELECT model, prompt_version, COUNT(*) FROM assertion_models GROUP BY 1, 2 "
                                        "ORDER BY 1, 2")]
        unmodelled = db.execute("SELECT COUNT(*) FROM assertions a LEFT JOIN assertion_models m ON m.assertion_id = a.id "
                                "WHERE a.method = 'llm' AND m.assertion_id IS NULL").fetchone()[0]
    return {"documents": documents, "documents_without_identity": without, "identities": identities,
            "llm_assertions": llm, "models": models, "llm_assertions_without_model": unmodelled}


_VISIBLE = ("SELECT a.relationship_id, a.id, a.kind, a.supersedes, a.valid_from, a.valid_to, a.exposure, a.source_status, "
            "d.published_at "
            "FROM assertions a JOIN documents d ON d.id = a.document_id WHERE d.available_at <= ? {} "
            "ORDER BY a.relationship_id, d.published_at, a.ordinal, a.id")
# Semantic reason codes that hide an assertion: the passage does not state the link with this counterparty and role, the
# counterparty is not a company the passage names, or the check was asked and never gave a valid verdict, so nothing
# shows the link stands. A wrong status, a link the check does not cover (XBRL) and an Exhibit 21 line are never hidden.
NO_SEMANTIC_RUN = "no run for this links input"
DENYING_REASONS = ("verdict wrong_counterparty", "verdict wrong_role", "verdict not_stated", "kind not_a_company",
                   "kind unnamed_company", "verdict failed", NO_SEMANTIC_RUN)
_NOT_DENIED = ("AND NOT EXISTS (SELECT 1 FROM check_outcomes c, json_each(c.reasons) j WHERE c.assertion_id = a.id "
               "AND c.check_name = 'semantic' AND c.model = ? AND c.prompt_version = ? "
               f"AND j.value IN ({', '.join('?' * len(DENYING_REASONS))}))")
Semantic = tuple[str, str]     # the model and prompt version of one stored semantic check run
SEMANTIC_SOURCES = ("llm", "text", "table")     # the methods whose links the semantic check covers


def semantic_runs(db: sqlite3.Connection) -> list[Semantic]:
    """The (model, prompt version) of each semantic check run the graph stores, in order."""
    if not has_table(db, "check_outcomes"):
        return []
    return [tuple(row) for row in db.execute("SELECT DISTINCT model, prompt_version FROM check_outcomes "
                                             "WHERE check_name = 'semantic' ORDER BY 1, 2")]


def chosen_run(db: sqlite3.Connection, wanted: str | None = None) -> Semantic | None:
    """The stored semantic check run to filter by: the only one, or the only one matching `wanted`, a model or
    `model@prompt_version`. None only when no run is named and the graph has no run and no link the check covers, where the
    filter could hide nothing.

    Raises:
        LinkgraphError: no run, or more than one, matches."""
    stored = semantic_runs(db)
    if not stored and not wanted and db.execute(f"SELECT 1 FROM assertions WHERE method IN ({', '.join('?' * len(SEMANTIC_SOURCES))}) LIMIT 1",
                                 SEMANTIC_SOURCES).fetchone() is None:
        return None
    model, _, prompt = (wanted or "").partition("@")
    runs = [run for run in stored if model in ("", run[0]) and prompt in ("", run[1])]
    if len(runs) != 1:
        raise LinkgraphError(f"the semantic filter needs exactly one stored run{' matching ' + wanted if wanted else ''}; the "
                             f"graph stores: {', '.join(f'{m}@{p}' for m, p in stored) or 'none'}. Name one as MODEL@PROMPT, "
                             "or load the graph with load.py --verdicts")
    return runs[0]


def _visible(db: sqlite3.Connection, cutoff: datetime, semantic: Semantic | None, relationship_id: int | None = None):
    """The assertions visible at the cutoff; with `semantic`, less those that run's verdict denies.

    Raises:
        ValueError: `semantic` names a run the graph does not store, so a typo never shows every link as checked."""
    clause, parameters = "", [_iso(cutoff)]
    if relationship_id is not None:
        clause, parameters = "AND a.relationship_id = ?", [*parameters, relationship_id]
    if semantic is not None:
        if semantic not in semantic_runs(db):
            raise ValueError(f"the graph stores no semantic check run of model {semantic[0]} and prompt {semantic[1]}")
        clause, parameters = f"{clause} {_NOT_DENIED}", [*parameters, *semantic, *DENYING_REASONS]
    return db.execute(_VISIBLE.format(clause), parameters)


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
    def __init__(self, path: str = ":memory:", *, uri: bool = False) -> None:
        self.db = sqlite3.connect(path, uri=uri)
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

    def record_extraction(self, document_id: str, extraction: Extraction, recorded_at: datetime) -> None:
        """Write once what extracted one document's links, creating the tables if absent."""
        if extraction.recorded not in RECORDED:
            raise ValueError(f"recorded must be one of {RECORDED}")
        _create(self.db, EXTRACTION_TABLES)
        self.db.execute("INSERT INTO document_extractions VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (document_id, extraction.extractor, extraction.rules_sha256, extraction.code_tag,
                         extraction.recorded, extraction.links_sha256, _iso(recorded_at)))

    def record_model(self, assertion_id: int, model: str | None, prompt_version: str | None) -> None:
        """Write once the model and prompt version an LLM link carried, creating the tables if absent."""
        _create(self.db, EXTRACTION_TABLES)
        self.db.execute("INSERT INTO assertion_models VALUES (?, ?, ?)", (assertion_id, model, prompt_version))

    def record_name(self, assertion_id: int, name: str) -> None:
        """Write once the `name:` node an assertion's counterparty took before a join, creating the table if absent."""
        _create(self.db, NAME_TABLES)
        self.db.execute("INSERT INTO assertion_names VALUES (?, ?)", (assertion_id, name))

    def record_firms(self, rows: Iterable[tuple[int, str]]) -> None:
        """Write once the business name given to each assertion's counterparty, creating the table if absent."""
        _create(self.db, FIRM_TABLES)
        self.db.executemany("INSERT INTO assertion_firms VALUES (?, ?)", rows)

    def record_shared_words(self, words: Iterable[str]) -> None:
        """Write the first words several listed firms' names share, creating the table if absent; the caller commits."""
        _create(self.db, SHARED_WORD_TABLES)
        self.db.executemany("INSERT INTO shared_words VALUES (?)", [(word,) for word in sorted(words)])

    def record_leis(self, rows: Iterable[tuple[str, str]]) -> None:
        """Write each node and an LEI its names matched, creating the table if absent; the caller commits."""
        _create(self.db, LEI_TABLES)
        self.db.executemany("INSERT INTO node_leis VALUES (?, ?)", sorted(set(rows)))

    def record_current_names(self, names: Mapping[str, str]) -> None:
        """Write the name node each joined node goes by today, creating the table if absent; the caller commits."""
        _create(self.db, CURRENT_NAME_TABLES)
        self.db.executemany("INSERT INTO current_names VALUES (?, ?)", sorted(names.items()))

    def leis(self) -> dict[str, set[str]]:
        """The LEIs each node's names matched; empty for a graph loaded without GLEIF."""
        out: dict[str, set[str]] = {}
        if has_table(self.db, "node_leis"):
            for node, lei in self.db.execute("SELECT node, lei FROM node_leis"):
                out.setdefault(node, set()).add(lei)
        return out

    def record_unnamed(self, rows: Iterable[Unnamed]) -> int:
        """Write once each unnamed counterparty, creating the table if absent; the caller commits."""
        found = list(rows)
        _create(self.db, UNNAMED_TABLES)
        self.db.executemany("INSERT INTO unnamed_counterparties (document_id, issuer, role, label, method, exposure, quote, "
                            "model, prompt_version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            [(u.document_id, u.issuer, u.role, u.label, u.method, u.exposure, u.quote, u.model,
                              u.prompt_version) for u in found])
        return len(found)

    def record_check_outcomes(self, outcomes: Iterable[CheckOutcome]) -> int:
        return write_check_outcomes(self.db, outcomes)

    def check_outcomes(self, cutoff: datetime, *, assertion_id: int | None = None,
                       relationship_id: int | None = None) -> list[CheckOutcome]:
        return read_check_outcomes(self.db, cutoff, assertion_id=assertion_id, relationship_id=relationship_id)

    def extraction_identity(self) -> dict[str, Any] | None:
        return extraction_identity(self.db)

    def state(self, relationship_id: int, cutoff: datetime, semantic: Semantic | None = None) -> State:
        """With `semantic`, the state from only the assertions that semantic check run does not deny."""
        visible = _visible(self.db, cutoff, semantic, relationship_id).fetchall()
        return _derive(relationship_id, cutoff, visible)

    def snapshot(self, cutoff: datetime, semantic: Semantic | None = None) -> list[State]:
        """Every relationship as it was knowable at the cutoff, leaving out those with nothing visible yet. One query; the
        same as `state()` for each relationship. With `semantic`, a relationship every assertion of which that run denies
        has nothing visible."""
        rows = _visible(self.db, cutoff, semantic)
        states = (_derive(id, cutoff, list(group)) for id, group in groupby(rows, key=lambda row: row["relationship_id"]))
        return [s for s in states if s.status != "unknown" or s.claims]
