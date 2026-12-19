"""Ask a model whether the SEC registrant a name resolved to is the company the filing means, and leave out the matches it
refuses: a name only one registrant ever used can still be another firm's ("Atlas", a chip partner and a shipping line).

    python -m linkgraph.annotation.match_judge --db GRAPH --dry-run
    python -m linkgraph.annotation.match_judge --db GRAPH --model SPEC
    python -m linkgraph.annotation.match_judge --db GRAPH --report

One question is asked per filer, written name and registrant, from the filer's first filing that wrote the name and
resolved to that registrant. Its answer holds for that filing and the filer's later ones, so a later filing never changes
an earlier date, and a new filing asks nothing already asked. The model names the company meant before it gives a verdict.
Unless the verdict is "same" and that company has one of the registrant's names, a second question compares the two, and
only its "different" refuses the match: a single verdict can contradict its own reason. A refused mention leaves its node
with no registrant from then on. An unanswered one keeps its match and is counted as awaiting, because most matches are
right. Answers are cached under llm_cache, as `resolve_judge`'s are.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from ..extract import llm_arm
from ..llm import judge
from ..llm.model import ModelClient
from ..reference.names import words
from ..store.master import registrant_names
from ..store.temporal import Store, has_table
from . import resolve_semis

if TYPE_CHECKING:
    from ..research.securities import Mention

PASSAGES = 8
PASSAGE_CHARS = 600
DIFFERENT, UNCLEAR = "different", "unclear"
GROUP_RULE = """Two names belong to the same company when one is the other's short form, initials, brand, former or later
name, or differs only in its legal form or spelling ("Ltd", "Limited", "Inc", "Corporation"). A subsidiary, branch,
division or parent in the same corporate group also counts as the same company here. A company that only shares a word
or its initials with the other, or that was split off and stands on its own, is a different one."""
QUESTION = judge.Question("check_match", f"""A company's filing names another company. A name lookup then found a record at
the SEC that has used the same name. The lookup compared names alone, so the record can belong to an unrelated company.
Say whether the company the filing names is the company in the record.

You are given the filer, the name as the filing writes it, the filing date, the passages that use it, each with the role
the named company plays to the filer, and the record: its names with their dates and its industry. The filer only gives
context. The named company is a separate business from the filer, so being its rival, customer or supplier says nothing
about whether the record is right.

First work out which company the filing means, from the name as written, the passages, what the filer does and what you
know of companies with that name. Then compare that company with the record.

{GROUP_RULE}

The industry on record is broad and may be out of date, so rely on what you know of the company in the record. A customer,
lender or investor may be in any industry. A competitor, supplier, distributor or technology partner must be able to play
that role to this filer: when the company in the record could not, the filing means another company, even if you cannot
name it. When the name as written is a place, or a general term such as a kind of bank, no company is meant and the
answer is "different".

Answer "same", "different", or "unclear" when you cannot tell. The verdict must follow from your reason.""", {
    "name": "record_match",
    "description": "Record which company the filing means, then whether the SEC record is that company's.",
    "input_schema": {"type": "object", "properties": {
        "company_meant": {"type": "string", "description": "the company the filing means, by its full name and what it "
                          "does, or what the name stands for if not a company"},
        "reason": {"type": "string", "description": "one sentence comparing that company with the one in the record"},
        "verdict": {"type": "string", "enum": ["same", DIFFERENT, UNCLEAR]}},
        "required": ["company_meant", "reason", "verdict"]}})
CONFIRM = judge.Question("confirm_match", f"""Say whether A and B are the same company. A is what a reader understood a
company filing to name. B is a company's record at the SEC: its names with their dates and its industry.

{GROUP_RULE}

The industry on record is broad and may be out of date, so rely on what you know of both. When A is a place or a general
term and not a company, answer "different". Answer "unclear" when A does not say enough to tell. The verdict must follow
from your reason.""", {
    "name": "record_comparison",
    "description": "Record whether A and B are the same company.",
    "input_schema": {"type": "object", "properties": {
        "reason": {"type": "string", "description": "one sentence on what A and B each are and how they relate"},
        "verdict": {"type": "string", "enum": ["same", DIFFERENT, UNCLEAR]}},
        "required": ["reason", "verdict"]}})

# A mention's node, the availability of its document and the name node its filing gave.
Key = tuple[str, datetime, str]


@dataclass(frozen=True)
class Match:
    """One question, and the mentions its answer holds for."""
    text: str
    name: str
    filer: str
    cik: str
    mentions: frozenset[Key]


@dataclass(frozen=True)
class Checked:
    refused: tuple[tuple[Match, str], ...]      # with the model's reason
    unclear: tuple[tuple[Match, str], ...]      # kept, as the model could not tell
    awaiting: int

    def applied_to(self, found: Mapping[str, Sequence[Mention]]) -> dict[str, list[Mention]]:
        """`found` with each refused mention in conflict with its node. Leaving it without a CIK would pass over a past one
        (`RegistrantMap`), though the filing shows the name means another company."""
        from ..research.securities import CONFLICT
        out = {key for match, _ in self.refused for key in match.mentions}
        return {node: [replace(m, cik=CONFLICT) if _key(node, m) in out else m for m in seen] for node, seen in found.items()}


def _key(node: str, mention: Mention) -> Key:
    return node, mention.available_at, mention.name or node


def _record(cik: str) -> list[str]:
    sub = resolve_semis._submissions(cik) or {}
    return ["Names: " + "; ".join(resolve_semis._dated_names(cik, {})), f"Industry: {sub.get('sicDescription') or 'not given'}"]


def _confirmation(match: Match, answer: Mapping[str, Any]) -> str | None:
    """The comparison an answer needs before it counts, or None where it found the registrant under one of its names."""
    meant = " ".join(str(answer.get("company_meant", "")).split())
    sub = resolve_semis._submissions(match.cik) or {}
    written = words(meant)
    names = (resolve_semis.registrant_words(n) for n, *_ in registrant_names(sub.get("name", ""), sub))
    if answer.get("verdict") == "same" and any(name and written[:len(name)] == name for name in names):
        return None
    return "\n".join([f"A: {meant or 'not known'}", f'A was written as "{match.name}"', "B:", *_record(match.cik)])


def _question(uses: Sequence[tuple[str, str, str, str]], filed: str, cik: str) -> tuple[str, str, str]:
    """The text asked, the name and the filer, from one filing's (name, filer, role, quote) rows. Everything in it is
    ordered, so an unchanged filing always meets its saved answer."""
    name = min(Counter(u[0] for u in uses).items(), key=lambda kv: (-kv[1], kv[0]))[0]
    filer = min(u[1] for u in uses)
    passages = {f"({role}) {' '.join(quote.split())[:PASSAGE_CHARS]}" for _, _, role, quote in uses if quote}
    lines = [f"Filer: {filer}", f"Name in the filing: {name}", f"Filing date: {filed}", "Passages:",
             *(f"- {p}" for p in sorted(passages, key=lambda p: (-len(p), p))[:PASSAGES]),
             "SEC record:", *_record(cik)]
    return "\n".join(lines), name, filer


def matches(store: Store, found: Mapping[str, Sequence[Mention]]) -> list[Match]:
    """The questions on the mentions of `found` that resolved to a registrant with a saved history; the others are never
    an identity (`research/securities.py`)."""
    cik_of = {_key(node, m): m.cik for node, seen in found.items() for m in seen
              if m.cik and resolve_semis._submissions_path(m.cik).exists()}
    named = has_table(store.db, "assertion_names")
    rows = store.db.execute(
        "SELECT r.source, r.target, a.raw_issuer, a.raw_counterparty, a.role, a.quote, d.id, d.available_at, d.published_at, "
        f"{'n.name' if named else 'NULL'} FROM assertions a JOIN relationships r ON r.id = a.relationship_id "
        "JOIN documents d ON d.id = a.document_id "
        f"{'LEFT JOIN assertion_names n ON n.assertion_id = a.id ' if named else ''}WHERE r.type != 'owns'")
    groups: dict[tuple[str, tuple[str, ...], str], dict[tuple[datetime, str], list[Any]]] = defaultdict(lambda: defaultdict(list))
    for source, target, issuer, raw, role, quote, document, available_at, published_at, name in rows:
        available = datetime.fromisoformat(available_at)
        for node, filer in ((source, target), (target, source)):
            key = (node, available, name or node)
            cik = cik_of.get(key)
            if cik is None:
                continue
            written = raw or key[2].partition(":")[2].replace("-", " ")
            use = (written, issuer or filer.partition(":")[2], role or "", quote or "")
            groups[filer, words(written), cik][available, document].append((use, published_at[:10], key))
    out = []
    for (_, _, cik), filings in sorted(groups.items()):
        first = filings[min(filings)]
        text, name, filer = _question([use for use, _, _ in first], first[0][1], cik)
        out.append(Match(text, name, filer, cik, frozenset(key for uses in filings.values() for _, _, key in uses)))
    return out


def check(store: Store, found: Mapping[str, Sequence[Mention]]) -> Checked:
    """What the saved answers say of `found`. Nothing is asked here."""
    answers, confirmed = resolve_semis.judged_answers(QUESTION), resolve_semis.judged_answers(CONFIRM)
    found_by: dict[str, list[tuple[Match, str]]] = defaultdict(list)
    awaiting = 0
    for match in matches(store, found):
        answer = answers.get(match.text)
        if answer is not None and (text := _confirmation(match, answer)) is not None:
            answer = confirmed.get(text)
        if answer is None:
            awaiting += 1
        else:
            found_by[answer.get("verdict", UNCLEAR)].append((match, str(answer.get("reason", ""))))
    return Checked(tuple(found_by[DIFFERENT]), tuple(found_by[UNCLEAR]), awaiting)


def _ask(question: judge.Question, texts: Iterable[str], client: ModelClient, model: str, jobs: int) -> judge.Asked:
    """Asks what is not cached, `jobs` at a time, then names `model` as the one whose answers `check` reads."""
    where = resolve_semis.judgement_folder(question)
    result = judge.Asked(answers={})
    for _, asked in llm_arm.asked(sorted(set(texts)), lambda text: judge.ask(question, [text], client, model, where), jobs):
        result.answers.update(asked.answers)
        result.requests += asked.requests
    where.mkdir(parents=True, exist_ok=True)
    (where / resolve_semis.MODEL_FILE).write_text(model + "\n", encoding="utf-8")
    return result


def ask(found: Sequence[Match], client: ModelClient, model: str, jobs: int = llm_arm.JOBS) -> judge.Asked:
    """Every match's question, then the comparisons its answers need."""
    first = _ask(QUESTION, (m.text for m in found), client, model, jobs)
    confirmations = {text for m in found if (answer := first.answers.get(m.text)) is not None
                     and (text := _confirmation(m, answer)) is not None}
    second = _ask(CONFIRM, confirmations, client, model, jobs)
    return judge.Asked({**first.answers, **second.answers}, first.requests + second.requests)


def ask_graph(db: Path, client: ModelClient, model: str, jobs: int = llm_arm.JOBS) -> judge.Asked:
    from ..research import securities
    store = securities.open_graph(db)
    try:
        found = securities.resolved_mentions(securities.name_nodes(store))
        return ask(matches(store, found), client, model, jobs)
    finally:
        store.db.close()


def summary(result: judge.Asked) -> str:
    missing = sum(answer is None for answer in result.answers.values())
    return (f"{len(result.answers) - missing} question(s) answered, {result.requests} asked now, "
            f"{missing} without a usable answer")


def report(checked: Checked) -> None:
    print(f"{len(checked.refused)} match(es) refused, {len(checked.unclear)} kept as unclear, {checked.awaiting} awaiting "
          "an answer.")
    for heading, listed in (("Refused:", checked.refused), ("Kept, but unclear:", checked.unclear)):
        if listed:
            print(heading)
        for match, reason in listed:
            registrant = (resolve_semis._submissions(match.cik) or {}).get("name", "")
            print(f"- {match.name} in {match.filer}'s filings, matched to {registrant} (CIK {match.cik}): {reason}")


def main(argv: Sequence[str] | None = None) -> int:
    from ..research import securities
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="a built graph, opened read-only")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="count what would be asked, with a rough number of tokens")
    mode.add_argument("--report", action="store_true", help="list the refused and unclear matches with their reasons, asking nothing")
    mode.add_argument("--model")
    parser.add_argument("--jobs", type=int, default=llm_arm.JOBS, help="requests in flight at once (default: %(default)s)")
    args = parser.parse_args(argv)
    if not (resolve_semis.NAMES / "cik-lookup-data.txt").exists():
        raise SystemExit("Run resolve_semis --fetch first: SEC's name lists are not saved yet.")
    store = securities.open_graph(args.db)
    found = securities.resolved_mentions(securities.name_nodes(store))
    if args.dry_run:
        texts = {m.text for m in matches(store, found)}
        waiting = texts - resolve_semis.judged_answers(QUESTION).keys()
        fixed = llm_arm.estimate_tokens(QUESTION.system) + llm_arm.estimate_tokens(str(QUESTION.tool))
        tokens = sum(fixed + llm_arm.estimate_tokens(text) for text in waiting)
        print(f"{len(texts)} match(es) to check, {len(waiting)} not answered yet: about {tokens:,} input tokens, "
              "and a short comparison for each answer that does not simply agree.")
        return 0
    if args.model:
        client, model, _ = llm_arm.client_for(args.model)
        print(summary(ask(matches(store, found), client, model, args.jobs)))
    report(check(store, found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
