"""Which registrants took over another's SEC registration, and so which anchors are one business (audit B4).

    python3 -m linkgraph.annotation.successions --submissions DIR             # offline: rewrites successions.json
    python3 -m linkgraph.annotation.successions --submissions DIR --model SPEC
                                                # also asks about each ambiguous succession filing; needs SEC_USER_AGENT

A registrant that takes over a predecessor's registration files an 8-K12B or an 8-K12G3, and the predecessor deregisters
with a Form 15 soon after. Both are in the saved submission histories, so the pairing is read from SEC's records, not typed.
A succession filing with exactly one deregistration of another saved registrant in the window after it is a succession by
structure. With several, the pairing only lists candidates, and a fixed question asked of the filing's own text
(`PREDECESSOR`) names the predecessor. With none, the predecessor's history is not saved.

Only the histories' `filings.recent` are saved (the older pages are not fetched), so a succession filed before a
registrant's most recent thousand filings is not seen. Histories are saved only for the corpus and the registrants its
filings name, so a predecessor outside them cannot be paired.

Every anchor in a chain takes the key of the chain's last registrant, the one that files for the business today: Avago and
Broadcom Limited are `broadcom`, Marvell Technology Group is `marvell`. A filing that names two predecessors joins both to
the chain. `relations_sheet.business` reads the result from successions.json, which this module writes.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from ..core.errors import LinkgraphError
from ..llm import judge
from ..sources.sec import filings as index
from ..sources.sec import transport
from ..core.files import write_atomically
from . import corpora
from .fetch_semis import ALL_MANIFEST_NAME, ANCHORS, PROTOTYPE_ANCHORS

ROOT = Path(__file__).resolve().parent
SUCCESSIONS = ROOT / "successions.json"
SUBMISSIONS = ROOT / "sec_names" / "submissions"
SUCCESSION_FORMS = frozenset({"8-K12B", "8-K12G3"})
# A predecessor's Form 15 follows its delisting, which in the saved histories came 1 to 12 days after the successor's
# filing; two weeks covers that and is not tuned beyond it.
WINDOW = timedelta(days=14)
COVER_CHARACTERS = 6000
STRUCTURE = "structure"
JUDGEMENT = "judgement"
RECORDED = "recorded before derivation"

PREDECESSOR = judge.Question(
    family="succession",
    system="""You read the opening of an SEC filing on Form 8-K12B or 8-K12G3, by which a registrant becomes the successor
issuer to another registrant's registration under Exchange Act Rule 12g-3.

Name the registrant or registrants whose registration this filer succeeds to, as the filing states them. Give each one's
name as written and its CIK if the filing states it. Name only a registrant the filing says it is the successor of. A
company it merely acquired, merged with or holds as a subsidiary is not a predecessor unless the filing says the filer is
its successor issuer. If the filing names none, return an empty list. Call record_predecessors once.""",
    tool={
        "name": "record_predecessors",
        "description": "Record the registrants this filer is the successor issuer of.",
        "input_schema": {"type": "object", "required": ["predecessors"], "properties": {"predecessors": {
            "type": "array", "items": {"type": "object", "required": ["name", "quote"], "properties": {
                "name": {"type": "string"},
                "cik": {"type": "string", "description": "only if the filing states it"},
                "quote": {"type": "string", "description": "the filing's words that make it the successor"}}}}}},
    },
)


@dataclass(frozen=True)
class Filing:
    cik: str
    registrant: str
    form: str
    accession: str
    filing_date: str
    primary_document: str = ""
    former_names: tuple[str, ...] = ()


@dataclass
class Succession:
    successor_cik: str
    successor: str
    predecessor_cik: str
    predecessor: str
    form: str
    accession: str
    filing_date: str
    basis: str
    deregistration: str = ""                    # the predecessor's Form 15 and its date, where one was paired
    candidates: list[str] = field(default_factory=list)


@dataclass
class Derived:
    successions: list[Succession]
    ambiguous: list[dict[str, Any]]             # filings with several candidates that no judgement has decided


def _recent(history: Mapping[str, Any]) -> list[Filing]:
    recent = (history.get("filings") or {}).get("recent") or {}
    cik = index.normalise_cik(history["cik"])
    former = tuple(f["name"] for f in history.get("formerNames", []) if f.get("name"))
    columns = zip(recent.get("form", []), recent.get("accessionNumber", []), recent.get("filingDate", []),
                  recent.get("primaryDocument", [""] * len(recent.get("form", []))))
    return [Filing(cik, history.get("name", ""), form, accession, on, document, former)
            for form, accession, on, document in columns]


def is_deregistration(form: str) -> bool:
    """Form 15 in each of its kinds (15-12B, 15-12G, 15-15D, and the 15F forms of foreign issuers)."""
    return form.split("-", 1)[0] in ("15", "15F")


def succession_filings(history: Mapping[str, Any]) -> list[Filing]:
    """The registrant's original 8-K12B and 8-K12G3 filings; amendments repeat a succession already filed."""
    return [f for f in _recent(history) if f.form in SUCCESSION_FORMS]


def candidates(filing: Filing, histories: Iterable[Mapping[str, Any]], window: timedelta = WINDOW) -> list[Filing]:
    """Deregistrations by other registrants filed on the succession's date or within `window` after it."""
    start = date.fromisoformat(filing.filing_date)
    return sorted((f for history in histories for f in _recent(history)
                   if f.cik != filing.cik and is_deregistration(f.form)
                   and start <= date.fromisoformat(f.filing_date) <= start + window),
                  key=lambda f: (f.filing_date, f.cik))


def _names(answer: Mapping[str, Any] | None) -> list[dict[str, str]]:
    return list((answer or {}).get("predecessors") or [])


def _judged(answer: Mapping[str, Any] | None, among: list[Filing]) -> list[Filing]:
    """The candidates the answer names: by the CIK it states, else by a name the candidate has used, compared as resolve_semis
    compares names. A name that fits two candidates chooses neither."""
    from .resolve_semis import registrant_words
    chosen = []
    for named in _names(answer):
        stated = re.sub(r"\D", "", named.get("cik") or "")
        key = registrant_words(named.get("name", ""))
        fits = [c for c in among if int(stated) == int(c.cik)] if stated else \
            [c for c in among if key and key in {registrant_words(n) for n in (c.registrant, *c.former_names)}]
        if len(fits) == 1:
            chosen.append(fits[0])
    return list(dict.fromkeys(chosen))


def derive(histories: Iterable[Mapping[str, Any]], answers: Mapping[str, Mapping[str, Any]] | None = None,
           recorded: Iterable[Succession] = (), window: timedelta = WINDOW) -> Derived:
    """Successions from saved histories. `answers` maps a succession filing's accession to `PREDECESSOR`'s answer about it;
    `recorded` are entries kept from an earlier file, which stand for an ambiguous filing until an answer decides it."""
    histories = list(histories)
    answers, kept = answers or {}, {}
    for entry in recorded:
        kept.setdefault(entry.accession, []).append(entry)
    out = Derived([], [])
    for history in histories:
        for filing in succession_filings(history):
            found = candidates(filing, histories, window)
            if len(found) == 1:
                chosen, basis = found, STRUCTURE
            else:
                chosen, basis = _judged(answers.get(filing.accession), found), JUDGEMENT
            if chosen:
                out.successions += [Succession(filing.cik, filing.registrant, f.cik, f.registrant, filing.form, filing.accession,
                                               filing.filing_date, basis, f"{f.form} {f.filing_date}",
                                               [c.cik for c in found] if len(found) > 1 else []) for f in chosen]
            elif len(found) > 1:
                out.successions += [Succession(**{**asdict(e), "candidates": [f.cik for f in found]})
                                    for e in kept.get(filing.accession, [])]
                out.ambiguous.append({"successor_cik": filing.cik, "successor": filing.registrant, "form": filing.form,
                                      "accession": filing.accession, "filing_date": filing.filing_date,
                                      "primary_document": filing.primary_document,
                                      "candidates": [{"cik": f.cik, "registrant": f.registrant,
                                                      "deregistration": f"{f.form} {f.filing_date}"} for f in found]})
    out.successions.sort(key=lambda s: (s.filing_date, s.successor_cik, s.predecessor_cik))
    return out


def business_groups(successions: Iterable[Succession], key_of: Mapping[str, str]) -> dict[str, str]:
    """Anchor key to business key, for each anchor that some succession joins to another registrant: the key of the last
    registrant of its chain, the one that is no other's predecessor. A chain whose last registrant is not an anchor is
    left out, as there is no key to give it.

    Raises:
        LinkgraphError: a registrant has two successors, so its chain has no single last registrant.
    """
    successor_of: dict[str, str] = {}
    for s in successions:
        if successor_of.setdefault(s.predecessor_cik, s.successor_cik) != s.successor_cik:
            raise LinkgraphError(f"{s.predecessor} ({s.predecessor_cik}) has two successors")
    groups = {}
    for predecessor in successor_of:
        last, seen = predecessor, {predecessor}
        while last in successor_of:
            last = successor_of[last]
            if last in seen:
                raise LinkgraphError(f"the succession chain through {predecessor} is a cycle")
            seen.add(last)
        if predecessor in key_of and last in key_of:
            groups[key_of[predecessor]] = key_of[last]
    return dict(sorted(groups.items()))


def anchor_keys(manifest: Path = ROOT / ALL_MANIFEST_NAME) -> dict[str, str]:
    """CIK to anchor key for the frozen sets, every registrant the all-years manifest holds and every corpus manifest
    beside it, so a registrant fetched from another anchor file is grouped too."""
    keys = {a.cik: a.key for a in ANCHORS + PROTOTYPE_ANCHORS}
    for path in (*(manifest.parent / name for name in corpora.manifest_names(manifest.parent)), manifest):
        if path.exists():
            slots = json.loads(path.read_text(encoding="utf-8"))["slots"].values()
            keys |= {e["cik"]: e["anchor"] for e in slots if "anchor" in e and "cik" in e}
    return keys


def read_histories(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("CIK*.json"))]


def cover_text(raw: bytes) -> str:
    """The opening of a filing's document as plain text, which holds the successor statement of an 8-K12B."""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw.decode("utf-8", "replace"))
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    return re.sub(r"\s+", " ", text).strip()[:COVER_CHARACTERS]


def fetch_cover(ambiguous: Mapping[str, Any]) -> str:
    """The cover text of an ambiguous succession filing, from SEC through the transport, which needs SEC_USER_AGENT."""
    url = f"{index.filing_base_url(ambiguous['successor_cik'], ambiguous['accession'])}/{ambiguous['primary_document']}"
    return cover_text(transport.http_get(url))


def ask_ambiguous(ambiguous: Iterable[Mapping[str, Any]], asker: Callable[[list[str]], judge.Asked],
                  cover: Callable[[Mapping[str, Any]], str] = fetch_cover) -> dict[str, dict[str, Any]]:
    """`PREDECESSOR`'s answer for each ambiguous filing, by accession; a filing the asker left unanswered is left out."""
    texts = {entry["accession"]: cover(entry) for entry in ambiguous}
    asked = asker(list(texts.values()))
    return {accession: answer for accession, text in texts.items() if (answer := asked.answers.get(text)) is not None}


def load(path: Path = SUCCESSIONS) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def recorded_entries(document: Mapping[str, Any]) -> list[Succession]:
    return [Succession(**entry) for entry in document.get("successions", []) if entry["basis"] == RECORDED]


def document(derived: Derived, key_of: Mapping[str, str], histories: int) -> dict[str, Any]:
    return {"schema": 1,
            "derived_from": f"the filings.recent of {histories} saved SEC submission histories",
            "window_days": WINDOW.days, "question": PREDECESSOR.version,
            "successions": [asdict(s) for s in derived.successions], "ambiguous": derived.ambiguous,
            "business": business_groups(derived.successions, key_of)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--submissions", type=Path, default=SUBMISSIONS, help="the folder of saved CIK##########.json histories")
    parser.add_argument("--out", type=Path, default=SUCCESSIONS)
    parser.add_argument("--model", help="ask PREDECESSOR about each ambiguous filing with this model (llm_arm.client_for)")
    args = parser.parse_args(argv)
    histories = read_histories(args.submissions)
    if not histories:
        raise SystemExit(f"No saved histories in {args.submissions}: run resolve_semis --fetch first")
    recorded = recorded_entries(load(args.out)) if args.out.exists() else []
    derived = derive(histories, recorded=recorded)
    if args.model and derived.ambiguous:
        from ..extract import llm_arm
        client, model, _ = llm_arm.client_for(args.model)
        answers = ask_ambiguous(derived.ambiguous, lambda texts: judge.ask(PREDECESSOR, texts, client, model, llm_arm.CACHE))
        derived = derive(histories, answers, recorded)
    written = document(derived, anchor_keys(), len(histories))
    write_atomically(args.out, (json.dumps(written, indent=1) + "\n").encode())
    for s in derived.successions:
        print(f"{s.filing_date} {s.form:7} {s.predecessor} -> {s.successor} ({s.basis})")
    for entry in derived.ambiguous:
        print(f"{entry['filing_date']} {entry['form']:7} {entry['successor']}: undecided among "
              f"{', '.join(c['registrant'] for c in entry['candidates'])}")
    print(f"business groups: {written['business']}. Written: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
