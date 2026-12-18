"""Phase 0 entity resolution test (FEASIBILITY.md item 7): resolve each counterparty named in semis_links.json to one SEC
registrant, or abstain.

    python3 -m linkgraph.annotation.resolve_semis --fetch     # needs SEC_USER_AGENT: SEC's name lists, then registrants' histories
    python3 -m linkgraph.annotation.resolve_semis             # offline: writes labels/resolution_dev.csv to be judged
    python3 -m linkgraph.annotation.resolve_semis --score     # the judged sheet, then its rows resolved again by this code
    python3 -m linkgraph.annotation.resolve_judge ...         # asks the judgement the last layer reads (see there)

Candidates are registrants with a ticker today (company_tickers.json), the corpus's own registrants, and past registrants
whose saved submission history shows an annual report, each under every name SEC lists for it, current and former
(cik-lookup-data.txt). Names are compared by `reference.names.words`, and SEC names also without their state of
incorporation ("QUALCOMM INC/DE"). A name holds only on its own dates, from the registrant's submission history. A mention
resolves to one registrant, the `basis` column saying how, or abstains:

- "unique name": exactly one candidate went by the mention's name on the filing date.
- Where none did, "defined short form": a filing that makes the mention defines it, as in `Taiwan Semiconductor
  Manufacturing Company Limited ("TSMC")` (`short_forms`), and every long form it is given resolves, by name or by prefix,
  to the same one registrant on the date.
- Else, where no candidate ever went by the mention's name, "unique prefix": the mention's words are the first words of a
  name in use on the date of exactly one candidate ("Cisco", "CISCO SYSTEMS, INC."), and that candidate's saved history
  shows it. A name with words after a legal form ("MURATA MANUFACTURING CO., LTD./ADR") names
  something other than the firm and is never matched by its first words.
- Else "judgement": a model chose one of the candidates that share the mention's first word, from the mention's passages
  and the candidates' dated names (`QUESTION`, asked by `resolve_judge`). Only saved answers are read: a mention not yet
  asked abstains as "awaiting judgement", one judged to be none of them as "judged none".

Holdout businesses' mentions are left out of the sheet."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core.files import read_sheet
from ..llm import judge
from ..parsing.tree import decode
from ..sources.sec import transport
from ..store.fragments import document_text
from ..store.master import STATE_SUFFIX, STILL_FILING_WITHIN, registrant_names
from . import short_forms
from . import corpora
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME
from ..reference.names import without_legal_form, words

ROOT = Path(__file__).resolve().parent
NAMES = ROOT / "sec_names"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
LOOKUP_URL = "https://www.sec.gov/Archives/edgar/cik-lookup-data.txt"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik}.json"
LINKS = "semis_links.json"
SHEET = ROOT / "labels" / "resolution_dev.csv"
COLUMNS = ("mention", "mentions", "roles", "first_filing", "cik", "registrant", "basis", "candidates", "verdict", "notes")
VERDICTS = {"right", "wrong", "should_abstain", "should_resolve"}
ANNUAL_REPORTS = {"10-K", "10-K405", "10-KT", "20-F", "40-F"}


@dataclass(frozen=True)
class Alias:
    """A caller's name for a registrant that matches none of its SEC names, valid on ISO dates from `valid_from` to
    `valid_to` inclusive (None is open), so a business that changed CIK maps each date to the registrant of that date."""
    name: str
    cik: str
    registrant: str
    valid_from: str | None = None
    valid_to: str | None = None

    def holds_on(self, on: str) -> bool:
        return (self.valid_from is None or self.valid_from <= on) and (self.valid_to is None or on <= self.valid_to)


# The hand-kept table is gone; its short forms now resolve through the layers above. Kept empty for the callers that pass
# their own aliases (research/securities.py).
ALIASES: tuple[Alias, ...] = ()
MODEL_FILE = "model"
NONE = "none"
QUESTION = judge.Question("resolve_mention", """You read how a company's SEC filing names another company, and a list of
SEC registrants. Say which registrant, if any, the filing means by that name on the filing date.

You are given the name as the filing writes it, the filing date, the passages that use it, and each candidate registrant's
CIK with the names it has filed under and the dates of each where known. Choose a candidate only when the name, read in its
passages, refers to that registrant itself on that date: the same company under a short form, a trade name or a spelling
of its own. A subsidiary, division or business unit counts as its registrant only when the passage names it as part of
that registrant. The company counts even if it registered with the SEC only after the filing date. Where the company's
business passed from one registrant to another, as when a new parent took it over, choose the one whose dated names show
it was that company on the filing date. A different company sharing a word of the name is not it. When no candidate fits,
or more than one could, answer "none".""", {
    "name": "choose_registrant",
    "description": "Record which candidate registrant the filing means.",
    "input_schema": {"type": "object", "properties": {
        "cik": {"type": "string", "description": "the CIK of the registrant meant, exactly as listed, or \"none\""},
        "reason": {"type": "string", "description": "one sentence on what in the passages and names decided it"}},
        "required": ["cik", "reason"]}})


def _matchable(key: tuple[str, ...]) -> tuple[str, ...]:
    """A key of name words, however it was made (a stored `name:` node id, or the scorers' frozen `words`), without the
    legal forms at its end, so "Diodes Incorporated" meets "DIODES INC /DEL/" and "NXP Semiconductors NV" meets
    "NXP SEMICONDUCTORS N.V."."""
    return without_legal_form(key)


def registrant_words(name: str) -> tuple[str, ...]:
    """The key a mention or an SEC name is matched under."""
    return words(STATE_SUFFIX.sub("", name))


def _firm_name(key: tuple[str, ...]) -> bool:
    """No legal form ends inside the key: words after one name a facility or a trust, not the firm ("murata manufacturing
    co ltd adr")."""
    return all(without_legal_form(key[:i]) == key[:i] for i in range(1, len(key)))


_indexed: list[Any] = [None, None]


def _name_index(names: Mapping[tuple[str, ...], set[str]]) -> dict[str, dict[Any, set[tuple[str, ...]]]]:
    """The candidate names by each run of their first words ("prefix", firm names only), by each word ("word") and by CIK
    ("cik"), built once per `names`."""
    if _indexed[0] is not names:
        prefix: dict[Any, set[tuple[str, ...]]] = defaultdict(set)
        by_word: dict[Any, set[tuple[str, ...]]] = defaultdict(set)
        by_cik: dict[Any, set[tuple[str, ...]]] = defaultdict(set)
        for key, ciks in names.items():
            if _firm_name(key):
                for i in range(1, len(key)):
                    prefix[key[:i]].add(key)
            for word in key:
                by_word[(word,)].add(key)
            for cik in ciks:
                by_cik[cik].add(key)
        _indexed[:] = [names, {"prefix": dict(prefix), "word": dict(by_word), "cik": dict(by_cik)}]
    return _indexed[1]


def _alias_index(aliases: Iterable[Alias]) -> dict[tuple[str, ...], list[Alias]]:
    index: dict[tuple[str, ...], list[Alias]] = defaultdict(list)
    for alias in aliases:
        index[registrant_words(alias.name)].append(alias)
    return dict(index)


def _listed() -> set[str]:
    """Registrants with a ticker today."""
    tickers = json.loads((NAMES / "company_tickers.json").read_text(encoding="utf-8"))
    return {str(row["cik_str"]).zfill(10) for row in tickers.values()}


def _pool() -> set[str]:
    """Today's ticker registrants and the corpus's own."""
    manifest = json.loads((ROOT / MANIFEST_NAME).read_text(encoding="utf-8"))["slots"]
    return _listed() | {e["cik"] for e in manifest.values()}


def _sec_names(keep: Callable[[str, tuple[str, ...]], bool]) -> dict[tuple[str, ...], set[str]]:
    names: dict[tuple[str, ...], set[str]] = defaultdict(set)
    with (NAMES / "cik-lookup-data.txt").open(encoding="latin-1") as handle:
        for line in handle:
            name, _, rest = line.rstrip("\n").rpartition(":")[0].rpartition(":")
            cik, key = rest.zfill(10), registrant_words(name)
            if key and keep(cik, key):
                names[key].add(cik)
    return names


def _filing_span(sub: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The registrant's first filing date and its last annual report's, from the saved history."""
    filings = sub.get("filings") or {}
    recent = filings.get("recent") or {}
    dates = [*recent.get("filingDate", []), *(f.get("filingFrom", "") for f in filings.get("files", []))]
    annual = [on for form, on in zip(recent.get("form", []), recent.get("filingDate", [])) if form in ANNUAL_REPORTS]
    return min((d for d in dates if d), default=None), max(annual, default=None)


def past_registrants(pool: set[str]) -> set[str]:
    """Registrants outside `pool` whose saved history shows an annual report: firms that have deregistered or since changed
    CIK. Only a reporting company counts, so an investment fund or a person sharing a firm's name never does."""
    out = set()
    for path in sorted((NAMES / "submissions").glob("CIK*.json")):
        cik = path.stem.removeprefix("CIK")
        if cik not in pool and _filing_span(json.loads(path.read_text(encoding="utf-8")))[1]:
            out.add(cik)
    return out


def _candidate_names(past: Iterable[str] = ()) -> dict[tuple[str, ...], set[str]]:
    """Normalised name to the CIKs that have used it, over candidate registrants only: the pool and `past`."""
    corpus = {e["cik"] for e in json.loads((ROOT / MANIFEST_NAME).read_text(encoding="utf-8"))["slots"].values()}
    universe = _pool() | set(past)
    names = _sec_names(lambda cik, _: cik in universe)
    # The parser has not yet met SEC's file. If it misreads the format, every mention would look unresolvable, so the
    # corpus's own registrants, which are certainly in the file, must all be found.
    found = set().union(*names.values()) if names else set()
    missing = sorted(corpus - found)
    if missing:
        raise SystemExit(f"cik-lookup-data.txt was not read as expected: {len(missing)} corpus registrant(s) missing, such as {missing[0]}")
    return names


def mentions(links_name: str = LINKS) -> dict[tuple[str, ...], dict[str, Any]]:
    links = json.loads((ROOT / links_name).read_text(encoding="utf-8"))
    out: dict[tuple[str, ...], dict[str, Any]] = {}
    for filing in links.values():
        if filing.get("holdout"):
            continue
        # Subsidiaries are the issuer's own entities, which almost never trade; the test is of the firms it deals with.
        for link in (l for l in filing["links"] if l["role"] != "subsidiary"):
            key = words(link["counterparty"])
            if not key:
                continue
            entry = out.setdefault(key, {"variants": Counter(), "roles": set(), "first_filing": link["filing_date"],
                                         "filings": {}, "quotes": defaultdict(set)})
            entry["variants"][link["counterparty"]] += 1
            entry["roles"].add(link["role"])
            entry["first_filing"] = min(entry["first_filing"], link["filing_date"])
            entry["filings"][link["slot"]] = link["filing_date"]
            if link.get("quote"):
                entry["quotes"][link["slot"]].add(link["quote"])
    return out


def filing_definitions() -> Callable[[str], dict[tuple[str, ...], set[str]]]:
    """A reader of the short forms each pinned filing's primary document defines, by slot, reading each document once. A
    filing not saved here defines none."""
    slots: dict[str, Any] = {}
    for name in (*corpora.manifest_names(ROOT), ALL_MANIFEST_NAME, MANIFEST_NAME):
        if (ROOT / name).exists():
            slots.update(json.loads((ROOT / name).read_text(encoding="utf-8"))["slots"])
    read: dict[str, dict[tuple[str, ...], set[str]]] = {}

    def defined(slot: str) -> dict[tuple[str, ...], set[str]]:
        if slot not in read:
            documents = (slots.get(slot) or {}).get("documents") or []
            path = ROOT / documents[0]["path"] if documents else None
            read[slot] = short_forms.defined(document_text(decode(path.read_bytes())[0])) if path and path.exists() else {}
        return read[slot]
    return defined


def judged_answers(question: judge.Question = QUESTION) -> dict[str, dict[str, Any]]:
    """Every saved answer to this wording of `question`, by input, from the model `resolve_judge` last named in the
    question's folder. Nothing is asked here."""
    where = judgement_folder(question)
    if not (where / MODEL_FILE).exists():
        return {}
    model = (where / MODEL_FILE).read_text(encoding="utf-8").strip()
    answers = {}
    for path in sorted(where.glob("*.json")):
        entry = json.loads(path.read_text(encoding="utf-8"))
        if entry.get("version") == question.version and entry.get("model") == model:
            answers[entry["input"]] = entry["answer"]
    return answers


def judgement_folder(question: judge.Question = QUESTION) -> Path:
    return ROOT / "llm_cache" / question.family


def _submissions_path(cik: str) -> Path:
    return NAMES / "submissions" / f"CIK{cik}.json"


def _submissions(cik: str) -> dict[str, Any] | None:
    path = _submissions_path(cik)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def name_in_use(cik: str, key: tuple[str, ...], on: str, past: bool = False, listed: bool = False) -> bool | None:
    """Whether the registrant went by this name on the date, None when its history has not been fetched. Each name holds over
    its own dates (`registrant_names`: the current one from the end of the latest former one). Unless the registrant has a
    ticker today (`listed`), which keeps a firm that stopped reporting but still trades (Hitachi), no name holds later than
    `STILL_FILING_WITHIN` after its last annual report: a firm that was acquired is not meant by later mentions. A past
    registrant's names also hold only from its first filing."""
    sub = _submissions(cik)
    if sub is None:
        return None
    first, last_annual = _filing_span(sub)
    if past and (first is None or on < first):
        return False
    if not listed and last_annual and on > (date.fromisoformat(last_annual) + STILL_FILING_WITHIN).isoformat():
        return False
    return any(registrant_words(name) == key and (since is None or since <= on) and (until is None or on <= until)
               for name, since, until, _ in registrant_names(sub.get("name", ""), sub))


def _in_use(names: Mapping[tuple[str, ...], set[str]], keys: Iterable[tuple[str, ...]], on: str,
            past: set[str] | frozenset[str], listed: set[str] | frozenset[str]) -> set[str]:
    """The candidates that went by one of `keys` on the date, or whose history is not saved."""
    return {cik for key in keys for cik in names.get(key, ())
            if name_in_use(cik, key, on, cik in past, cik in listed) is not False}


def _by_prefix(names: Mapping[tuple[str, ...], set[str]], match: tuple[str, ...], on: str,
               past: set[str] | frozenset[str], listed: set[str] | frozenset[str]) -> set[str]:
    return _in_use(names, _name_index(names)["prefix"].get(match, ()), on, past, listed)


def _unique_prefix(names: Mapping[tuple[str, ...], set[str]], match: tuple[str, ...], on: str,
                   past: set[str] | frozenset[str], listed: set[str] | frozenset[str]) -> str | None:
    """The one candidate the mention's words begin a name of, on the date. Matching by first words is weaker evidence than
    a whole name, so its history must be saved and show the name in use; a candidate without one still counts against
    uniqueness."""
    found = _by_prefix(names, match, on, past, listed)
    if len(found) != 1:
        return None
    (cik,) = found
    keys = _name_index(names)["prefix"].get(match, ())
    return cik if any(cik in names[k] and name_in_use(cik, k, on, cik in past, cik in listed) for k in keys) else None


def _by_name_or_prefix(names: Mapping[tuple[str, ...], set[str]], name: str, on: str,
                       past: set[str] | frozenset[str], listed: set[str] | frozenset[str]) -> set[str]:
    match = _matchable(words(name))
    exact = _in_use(names, [match], on, past, listed)
    prefixed = _unique_prefix(names, match, on, past, listed)
    return exact or ({prefixed} if prefixed else set())


def judgement_candidates(names: Mapping[tuple[str, ...], set[str]], match: tuple[str, ...], on: str,
                         past: set[str] | frozenset[str] = frozenset(),
                         listed: set[str] | frozenset[str] = frozenset()) -> set[str]:
    """The registrants a judgement chooses among: those with a name in use on the date that has the mention's first word
    among its words, or whose first word begins the mention's letters run together ("TowerJazz", "TOWER SEMICONDUCTOR")."""
    if not match:
        return set()
    index, joined = _name_index(names), "".join(match)
    keys = set(index["word"].get(match[:1], ()))
    # One letter begins too many names to say anything ("T" against "TowerJazz").
    for end in range(2, len(joined) + 1):
        keys |= {key for key in index["word"].get((joined[:end],), ()) if key[0] == joined[:end]}
    return _in_use(names, keys, on, past, listed)


def _dated_names(cik: str, names: Mapping[tuple[str, ...], set[str]]) -> list[str]:
    sub = _submissions(cik)
    if sub is None:
        return sorted(" ".join(key).upper() + " (dates unknown)" for key in _name_index(names)["cik"].get(cik, ()))
    return [f"{name} ({since or 'unknown'} to {until or 'now'})" for name, since, until, _ in registrant_names(sub.get("name", ""), sub)]


def judgement_input(mention: str, on: str, passages: Iterable[str], candidates: Iterable[str],
                    names: Mapping[tuple[str, ...], set[str]]) -> str:
    """The text a judgement is asked and cached under, the same for the asking command and `resolve`: everything in it is
    sorted, so an unchanged mention always meets its saved answer."""
    lines = [f"Name in the filing: {mention}", f"Filing date: {on}", "Passages:"]
    lines += [f"- {passage}" for passage in sorted(set(passages))]
    lines.append("Candidate registrants:")
    for cik in sorted(candidates):
        lines.append(f"- CIK {cik}: " + "; ".join(_dated_names(cik, names)))
    return "\n".join(lines)


def judgement_of(entry: Mapping[str, Any], match: tuple[str, ...], names: Mapping[tuple[str, ...], set[str]],
                 past: set[str] | frozenset[str] = frozenset(),
                 listed: set[str] | frozenset[str] = frozenset()) -> tuple[str, set[str]] | None:
    """The question for a mention, with its candidates, or None where it has none or no passage from its first filing."""
    on = entry["first_filing"]
    filings = entry.get("filings") or {}
    passages = [q for slot, quotes in (entry.get("quotes") or {}).items() if filings.get(slot) == on for q in quotes]
    candidates = judgement_candidates(names, match, on, past, listed)
    if not passages or not candidates:
        return None
    mention = entry["variants"].most_common(1)[0][0]
    return judgement_input(mention, on, passages, candidates, names), candidates


def _defined_as(entry: Mapping[str, Any], keys: Iterable[tuple[str, ...]],
                defined_in: Callable[[str], Mapping[tuple[str, ...], set[str]]] | None) -> set[str]:
    """The long forms the filings that make the mention give it."""
    if defined_in is None:
        return set()
    return {full for slot in sorted(entry.get("filings") or {}) for key in keys for full in defined_in(slot).get(key, ())}


def resolve(found: dict[tuple[str, ...], dict[str, Any]], names: dict[tuple[str, ...], set[str]],
            past: set[str] | frozenset[str] = frozenset(), listed: set[str] | frozenset[str] = frozenset(),
            aliases: Iterable[Alias] = ALIASES, *,
            defined_in: Callable[[str], Mapping[tuple[str, ...], set[str]]] | None = None,
            judged: Mapping[str, Mapping[str, Any]] | None = None) -> list[dict[str, Any]]:
    """One sheet row per mention. `past` holds the candidates outside today's tickers and the corpus (`past_registrants`),
    `listed` those with a ticker today (`_listed`). The short-form layer needs `defined_in` (`filing_definitions`) and each
    mention's `filings`; the judgement layer needs `judged` (`judged_answers`) and each mention's `quotes`."""
    by_alias = _alias_index(aliases)
    rows = []
    for key, entry in sorted(found.items(), key=lambda kv: -sum(kv[1]["variants"].values())):
        on, match = entry["first_filing"], _matchable(key)
        ciks = sorted(names.get(match, ()))
        dated = {c for c in ciks if name_in_use(c, match, on, c in past, c in listed) is not False}
        aliased = {a.cik for a in by_alias.get(match, ()) if a.holds_on(on)}
        chosen, candidates = dated | aliased, set(ciks) | aliased
        cik, basis, registrant = "", "no candidate", ""
        if len(chosen) == 1:
            cik = next(iter(chosen))
            basis = "unique name" if cik in dated else "alias"
            registrant = next((a.registrant for a in by_alias.get(match, ()) if a.cik == cik), "")
        elif chosen:
            basis = "several candidates"
        else:
            long_forms = _defined_as(entry, {key, match}, defined_in)
            meant = [_by_name_or_prefix(names, full, on, past, listed) for full in sorted(long_forms)]
            prefixed = _by_prefix(names, match, on, past, listed)
            question = judgement_of(entry, match, names, past, listed) if judged is not None else None
            if long_forms and all(len(m) == 1 for m in meant) and len(set().union(*meant)) == 1:
                (cik,), basis, candidates = meant[0], "defined short form", candidates | meant[0]
            # A name some candidate went by on other dates means that firm, never one whose later name it begins
            # ("Motorola" in 2019 is not MOTOROLA SOLUTIONS).
            elif not ciks and (unique := _unique_prefix(names, match, on, past, listed)) is not None:
                cik, basis, candidates = unique, "unique prefix", candidates | prefixed
            elif question is not None:
                text, offered = question
                answer = (judged or {}).get(text)
                choice = str(answer.get("cik", "")).strip() if isinstance(answer, Mapping) else ""
                candidates |= offered
                if choice in offered:
                    cik, basis = choice, "judgement"
                elif choice == NONE:
                    basis = "judged none"
                else:
                    basis = "awaiting judgement"
            elif prefixed and not ciks:
                basis = "several candidates" if len(prefixed) > 1 else "prefix without a dated name"
                candidates |= prefixed
            elif ciks:
                basis = "name not in use on the filing date"
        if cik:
            registrant = ((_submissions(cik) or {}).get("name") or registrant
                          or min((" ".join(k).upper() for k in _name_index(names)["cik"].get(cik, ())), default=""))
        rows.append({"mention": entry["variants"].most_common(1)[0][0], "mentions": sum(entry["variants"].values()),
                     "roles": "/".join(sorted(entry["roles"])), "first_filing": entry["first_filing"], "cik": cik,
                     "registrant": registrant, "basis": basis, "candidates": len(candidates), "verdict": "",
                     "notes": ""})
    return rows


def fetch(refresh: bool = False, links_names: Iterable[str] = (LINKS,)) -> int:
    """Save SEC's name lists afresh and each wanted registrant's submission history. A saved history is kept unless
    `refresh`, so rebuilding the graph later reads the same histories the last build did. The names wanted are those
    `links_names` mention: semis_links.json by default, or a corpus's links file (corpora.py)."""
    (NAMES / "submissions").mkdir(parents=True, exist_ok=True)
    for url, name in ((TICKERS_URL, "company_tickers.json"), (LOOKUP_URL, "cik-lookup-data.txt")):
        (NAMES / name).write_bytes(transport.http_get(url, use_cache=False))
        print(f"saved {name}", flush=True)
    names = _candidate_names()
    keys = {_matchable(key) for name in links_names for key in mentions(name)}
    matched = {next(iter(ciks)) for key, ciks in names.items() if key in keys and len(ciks) == 1}
    # A match by first words needs the candidate's dates (`_unique_prefix`).
    prefixed = {cik for key in keys for name in _name_index(names)["prefix"].get(key, ()) for cik in names[name]} - matched
    # The corpus registrants' own histories date the names the graph loader matches them under (store/load.py).
    corpus = {entry["cik"] for name in (MANIFEST_NAME, ALL_MANIFEST_NAME, *corpora.manifest_names(ROOT)) if (ROOT / name).exists()
              for entry in json.loads((ROOT / name).read_text(encoding="utf-8"))["slots"].values()}
    # Registrants outside the pool that have used a mentioned name: their histories say whether they are past registrants
    # and when they went by it.
    pool = _pool()
    outside = set().union(*_sec_names(lambda cik, key: key in keys and cik not in pool).values())
    wanted = sorted(matched | prefixed | corpus | outside)
    kept = 0
    for cik in wanted:
        path = NAMES / "submissions" / f"CIK{cik}.json"
        if path.exists() and not refresh:
            kept += 1
            continue
        path.write_bytes(transport.http_get(SUBMISSIONS_URL.format(cik=cik)))
    print(f"saved the submission histories of {len(matched)} matched, {len(prefixed)} matched by first words, "
          f"{len(corpus - matched - prefixed)} other corpus and {len(outside - matched - prefixed - corpus)} outside "
          f"registrant(s) with a mentioned name" + (f", keeping {kept} already saved (--refresh fetches them again)" if kept else ""))
    return 0


def rescored(rows: Iterable[Mapping[str, str]], resolved: Mapping[str, str]) -> dict[str, list[Mapping[str, str]]]:
    """The judged rows grouped by what resolving them again (`resolved`: mention to CIK, "" to abstain) does to their verdict.
    A verdict holds while the CIK is unchanged; a CIK on a should_abstain row is wrong; a newly resolved CIK on any other
    row waits for the owner's verdict."""
    out: dict[str, list[Mapping[str, str]]] = defaultdict(list)
    for row in rows:
        verdict, old, new = row["verdict"].strip(), row["cik"], resolved[row["mention"]]
        if new == old:
            group = {"right": "right", "wrong": "wrong", "should_abstain": "abstained", "should_resolve": "missed"}[verdict]
        elif not new:
            group = {"right": "missed", "wrong": "abstained"}.get(verdict, "missed")
        elif verdict == "should_abstain":
            group = "wrong"
        else:
            group = "to judge"
        out[group].append(row)
    return dict(out)


def sheet_entry(row: Mapping[str, str], context: Mapping[tuple[str, ...], Mapping[str, Any]]) -> tuple[tuple[str, ...], dict[str, Any]]:
    """A sheet row as the mention `resolve` reads, on the row's own date, with the filings and passages of its key in
    `context` (`mentions`), which a row does not carry."""
    key = words(row["mention"])
    return key, {**context.get(key, {}), "variants": Counter({row["mention"]: int(row["mentions"] or 1)}),
                 "roles": set(row["roles"].split("/")), "first_filing": row["first_filing"]}


def score(with_past: bool = False) -> int:
    rows = read_sheet(SHEET)
    judged = [r for r in rows if r["verdict"].strip()]
    bad = [r["mention"] for r in judged if r["verdict"].strip() not in VERDICTS]
    if bad:
        print(f"verdicts must be one of {sorted(VERDICTS)}: {bad[:5]}")
        return 1
    resolved = [r for r in judged if r["cik"]]
    right = sum(r["verdict"] == "right" for r in resolved)
    resolvable = [r for r in judged if r["verdict"] in ("right", "should_resolve") or (r["cik"] and r["verdict"] == "wrong")]
    print(f"{len(judged)} of {len(rows)} mentions judged.")
    print(f"precision {right}/{len(resolved)}; coverage of resolvable mentions {right}/{len(resolvable)}; "
          f"abstentions {sum(not r['cik'] for r in judged)}/{len(judged)}")
    if not (NAMES / "cik-lookup-data.txt").exists():
        return 0
    past = past_registrants(_pool()) if with_past else set()
    names, listed = _candidate_names(past), _listed()
    # The filings and passages of each mention, for the short-form and judgement layers; a sheet row carries neither.
    context = mentions() if (ROOT / "semis_links.json").exists() else {}
    layers = {"defined_in": filing_definitions(), "judged": judged_answers()}
    # One row at a time: rows judged apart can share a key now ("Qualcomm" and "Qualcomm Incorporated"), each on its own date.
    again = {r["mention"]: resolve(dict([sheet_entry(r, context)]), names, past, listed, **layers)[0] for r in judged}
    groups = rescored(judged, {mention: r["cik"] for mention, r in again.items()})
    count = Counter({group: len(members) for group, members in groups.items()})
    right, wrong, pending = count["right"], count["wrong"], count["to judge"]
    print(f"\nResolved again by this code{' with past registrants' if with_past else ''}: {right} right, {wrong} wrong, "
          f"{pending} to judge, {count['missed']} that should resolve and do not, {count['abstained']} abstained.")
    print(f"coverage {right}/{len(resolvable)} confirmed, {right + pending}/{len(resolvable)} if every row to judge is right; "
          f"precision {right}/{right + wrong} confirmed")
    for row in groups.get("to judge", []):
        new = again[row["mention"]]
        print(f"  to judge: {row['mention']!r} ({row['first_filing']}, was {row['verdict']}) -> {new['cik']} "
              f"{new['registrant']} [{new['basis']}]")
    for row in groups.get("wrong", []):
        if row["verdict"] == "should_abstain":
            print(f"  against should_abstain: {row['mention']!r} ({row['first_filing']}) -> {again[row['mention']]['cik']} "
                  f"[{again[row['mention']]['basis']}]")
    for row in groups.get("missed", []):
        if row["verdict"] == "right":
            print(f"  no longer resolved: {row['mention']!r} ({row['first_filing']}), was {row['cik']} "
                  f"[{again[row['mention']]['basis']}]")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--score", action="store_true")
    parser.add_argument("--refresh", action="store_true", help="with --fetch, fetch saved submission histories again")
    parser.add_argument("--links", action="append", metavar="FILE",
                        help=f"with --fetch, a links file under the annotation folder whose names to look up, repeatable "
                             f"(default: {LINKS}); a corpus gives its own, such as corpus_NAME_links.json")
    parser.add_argument("--no-past-registrants", action="store_false", dest="past_registrants",
                        help="exclude registrants outside today's tickers and the corpus")
    args = parser.parse_args(argv)
    if args.refresh and not args.fetch:
        parser.error("--refresh needs --fetch")
    if args.links and not args.fetch:
        parser.error("--links needs --fetch")
    if args.fetch:
        return fetch(args.refresh, args.links or (LINKS,))
    if args.score:
        return score(args.past_registrants)
    if not (NAMES / "cik-lookup-data.txt").exists():
        raise SystemExit("Run with --fetch first: SEC's name lists are not saved yet.")
    if SHEET.exists():
        raise SystemExit(f"{SHEET} exists and may hold verdicts; move it away to write it again")
    past = past_registrants(_pool()) if args.past_registrants else set()
    rows = resolve(mentions(), _candidate_names(past), past, _listed(), defined_in=filing_definitions(),
                   judged=judged_answers())
    with SHEET.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} mentions: {Counter(r['basis'] for r in rows)}. Judge them in {SHEET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
