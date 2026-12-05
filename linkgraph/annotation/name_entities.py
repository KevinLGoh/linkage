"""Name the one business behind each counterparty of a links file, as of each filing's date, or say there is none.

    python -m linkgraph.annotation.name_entities --links semis_all_links.json --dry-run
    python -m linkgraph.annotation.name_entities --links semis_all_links.json --model SPEC

An extractor copies a counterparty as the filing writes it, so one firm reaches the graph under many names ("Foxconn",
"Foxconn Technology Group", "Hon Hai Precision Industry Co., Ltd./Foxconn"), a product stands in for its maker ("Sony
PlayStation 4") and a description stands in for a firm ("OEMs in China"). A model reads each name with the quotes it came
from and gives the legal name of the business meant, as that business was named on the filing date, or no name where the
counterparty is several firms, an unnamed firm or no business at all. It is asked for the name on the filing date, not
today's, so a graph built at a cutoff never shows a name that came later. The loader puts that name in place of the
written one before a node is made (`load.py --entities`), so every spelling of one firm meets on one node and a link
without one firm makes none. There is no list of names or patterns: the judgement is the model's, cached by digest.

A written name is asked about once, with every filing that uses it, oldest first, so the model gives one business the
same name throughout and changes it only where the business itself was renamed or the filings mean another one. Names
share a request up to `USES` numbered uses (a name in one filing), and a name with more uses than that spans requests. A
use the reply leaves out, answers malformed, or answers under another name than its own (each answer repeats the name, so
a reply that mixes up its numbers is caught), sends each name of that request back to be asked alone, in the same run; a
use still unanswered then gets no answer and loads as written; such a reply is not cached, so the
next run asks that request again. A written name given more than one business across filings is reported
(`spellings_split`). The answers go to `<links stem>.entities.<model>.<prompt version>.json` beside the links file, keyed
by slot and the link's position in its slot, with the SHA-256 of the links file they belong to."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..extract import arm_tags, llm_arm
from ..llm import judge
from ..llm.model import ModelClient
from ..reference.names import words
from ..store.load import KIND

ROOT = Path(__file__).resolve().parent
USES = 20                       # numbered uses per request, so every answer fits judge.MAX_OUTPUT
QUOTES = 3                      # quotes shown per use
QUOTE_CHARACTERS = 400
COMPANY, PRODUCT = "company", "product"
KINDS = (COMPANY, PRODUCT, "several", "unnamed", "not_a_business")
QUESTION = judge.Question("name_entity", """You read names an extractor copied from SEC filings. Each name is listed with
every filing that uses it, oldest first, and each numbered use gives the filer, the filing date and the quotes the name
came from. For each use, say which single business the name itself means there, and give that business's full legal name
as it was on that filing date. With each answer, repeat the name the use is listed under, as written.

- company: the name means one business enterprise that makes or sells goods or services for profit. Give its legal name on
  the filing date, even if it was renamed or taken over later. A trade name, short form or the legal name joined to a
  trade name ("X Co., Ltd./Y") all mean the one business: give its legal name once. A subsidiary, division or joint
  venture the name means is that business, not its parent or its owners.
- product: the name means a product, brand, platform or service. Give the legal name, on the filing date, of the business
  that made or sold it.
- several: two or more firms counted together, or firms described by their type, place or market ("OEMs in China").
- unnamed: one firm the filing does not name ("Customer A", "a large OEM").
- not_a_business: a government body, court, country, person, standard, nonprofit, index or anything else that is not a
  business.

Answer for the business the name refers to, never another business the quote mentions beside it. Where the uses of one
name mean the same business, give it the same legal name, written the same way, in every use; change it only from the date
the business itself was renamed, or where a filing plainly means another business. Give a name only for company and
product, and leave it empty otherwise. Use the quotes and what you know of the business. Where you cannot tell its legal
name, give the name as the filings write it, without words that only describe it.""", {
    "name": "record_entities",
    "description": "Record the business each numbered use of a name means.",
    "input_schema": {"type": "object", "required": ["names"], "properties": {"names": {"type": "array", "items": {
        "type": "object", "required": ["number", "name", "kind", "entity"],
        "properties": {"number": {"type": "integer", "description": "the use's number"},
                       "name": {"type": "string", "description": "the name this use is listed under, as written"},
                       "kind": {"type": "string", "enum": list(KINDS)},
                       "entity": {"type": "string",
                                  "description": "the legal name on the filing date, for company and product; else empty"}}}}}}})

Owner = tuple[str, int]


def asked_links(slots: Mapping[str, Mapping[str, Any]]) -> dict[str, list[tuple[int, dict[str, Any]]]]:
    """By slot, the links the loader would make a node from a name for: not a subsidiary, which Exhibit 21 already gives
    by legal name, nor the extraction prompt's own word for an unnamed counterparty, nor a status the loader skips."""
    found: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for slot in sorted(slots):
        for ordinal, link in enumerate(slots[slot]["links"]):
            if link["role"] == "subsidiary" or link["status"] not in KIND \
                    or link["counterparty"].strip().lower() == llm_arm.UNNAMED:
                continue
            found.setdefault(slot, []).append((ordinal, link))
    return found


def uses(slots: Mapping[str, Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """By written name, each filing that uses it, oldest first: its filer, date, distinct quotes and the links it answers
    for."""
    found: dict[str, dict[str, dict[str, Any]]] = {}
    for slot, links in asked_links(slots).items():
        for ordinal, link in links:
            use = found.setdefault(link["counterparty"], {}).setdefault(slot, {
                "issuer": link["issuer"], "filed": link["filing_date"], "quotes": [], "owners": []})
            if link["quote"] not in use["quotes"]:
                use["quotes"].append(link["quote"])
            use["owners"].append((slot, ordinal))
    return {name: sorted(by_slot.values(), key=lambda use: (use["filed"], use["issuer"]))
            for name, by_slot in sorted(found.items())}


Part = tuple[str, list[dict[str, Any]]]


def packed(slots: Mapping[str, Mapping[str, Any]], size: int = USES) -> list[list[Part]]:
    """The names and their uses each request holds. Names fill a request in turn; one with more uses than fit goes on in
    the next."""
    out: list[list[Part]] = [[]]
    for name, found in uses(slots).items():
        for start in range(0, len(found), size):
            part = found[start:start + size]
            if sum(len(held) for _, held in out[-1]) + len(part) > size:
                out.append([])
            out[-1].append((name, part))
    return [request for request in out if request]


def rendered(parts: Sequence[Part]) -> tuple[str, list[list[Owner]], list[str]]:
    """A request's text and, for each numbered use in it, the links it answers for and the name it uses."""
    blocks: list[str] = []
    owners: list[list[Owner]] = []
    named: list[str] = []
    for name, part in parts:
        lines = [f"Name: {json.dumps(name, ensure_ascii=False)}"]
        for use in part:
            owners.append(use["owners"])
            named.append(name)
            lines.append(f"  [{len(owners)}] {use['issuer']}, filed {use['filed']}")
            lines += [f"      quote: {json.dumps(q[:QUOTE_CHARACTERS], ensure_ascii=False)}" for q in use["quotes"][:QUOTES]]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks), owners, named


def requests(slots: Mapping[str, Mapping[str, Any]], size: int = USES) -> list[tuple[str, list[list[Owner]], list[str]]]:
    return [rendered(parts) for parts in packed(slots, size)]


def parse(answer: Any, names: Sequence[str]) -> list[dict[str, str] | None]:
    """Each numbered use's answer, or None where it is missing, malformed, given twice differently, or given for another
    name than the use's own (`names`, by use), which shows the reply mixed up its numbers. A company or product with no
    name has no answer: it names no business, and the kind alone would drop the link."""
    given: dict[int, set[tuple[str, str]]] = {}
    for item in (answer or {}).get("names", []) if isinstance(answer, dict) else []:
        if not isinstance(item, dict):
            continue
        number, kind, entity, written = item.get("number"), item.get("kind"), item.get("entity"), item.get("name")
        if not isinstance(number, int) or isinstance(number, bool) or kind not in KINDS or not isinstance(entity, str):
            continue
        if not 1 <= number <= len(names) or not isinstance(written, str) or words(written) != words(names[number - 1]):
            continue
        entity = entity.strip() if kind in (COMPANY, PRODUCT) else ""
        if kind in (COMPANY, PRODUCT) and not entity:
            continue
        given.setdefault(number, set()).add((kind, entity))
    return [{"kind": next(iter(given[n]))[0], "entity": next(iter(given[n]))[1]} if len(given.get(n, ())) == 1 else None
            for n in range(1, len(names) + 1)]


def name(slots: Mapping[str, Mapping[str, Any]], client: ModelClient, model: str, cache: Path) -> dict[str, Any]:
    """Every asked link's answer by slot and ordinal (a string, as JSON keys are), and the counts of requests made and of
    links left without an answer. A request of several names that comes back with any use unanswered is asked again one
    name to a request, so one name the model stumbles on costs only its own answers; a request whose names have all been
    answered that way is not asked again whole."""
    by_link: dict[str, dict[str, dict[str, str]]] = {}
    missing = 0
    made = 0

    def keep(answers: Mapping[str, Any], work: Sequence[tuple[str, list[list[Owner]], list[str]]]) -> None:
        nonlocal missing
        for text, owners, names in work:
            found = parse(answers.get(text), names)
            for answer, links in zip(found, owners):
                for slot, ordinal in links:
                    if answer is None:
                        missing += 1
                    else:
                        by_link.setdefault(slot, {})[str(ordinal)] = answer
            # judge.ask caches any reply it can read; one that left a use unanswered is removed, so a later run asks again.
            if not all(found):
                (cache / f"{judge.cache_key(QUESTION, model, text)}.json").unlink(missing_ok=True)

    def answered(work: tuple[str, list[list[Owner]], list[str]]) -> bool:
        return all(parse(judge.cached(QUESTION, model, work[0], cache), work[2]))

    whole, alone = [], []
    for parts in packed(slots):
        singles = [rendered([part]) for part in parts]
        if len(parts) > 1 and all(answered(single) for single in singles):
            alone += singles
        else:
            whole.append((parts, rendered(parts)))
    asked = judge.ask(QUESTION, [work[0] for _, work in whole], client, model, cache)
    made += asked.requests
    complete = []
    for parts, work in whole:
        if len(parts) > 1 and not all(parse(asked.answers.get(work[0]), work[2])):
            (cache / f"{judge.cache_key(QUESTION, model, work[0])}.json").unlink(missing_ok=True)
            alone += [rendered([part]) for part in parts]
        else:
            complete.append(work)
    keep(asked.answers, complete)
    again = judge.ask(QUESTION, [work[0] for work in alone], client, model, cache)
    made += again.requests
    keep(again.answers, alone)
    return {"entities": by_link, "requests": made, "missing": missing}


def spellings_split(slots: Mapping[str, Mapping[str, Any]], entities: Mapping[str, Mapping[str, Mapping[str, str]]]
                    ) -> dict[str, set[str]]:
    """The written names given more than one business across their filings, each with the businesses given. A rename
    between filings is one cause, and a fair one; an answer that wavers is another."""
    given: dict[str, set[str]] = {}
    for slot, answers in entities.items():
        for ordinal, answer in answers.items():
            given.setdefault(slots[slot]["links"][int(ordinal)]["counterparty"], set()).add(answer["entity"])
    return {written: found for written, found in given.items() if len(found) > 1}


def entities_path(links: Path, model: str) -> Path:
    """Named by model and prompt version, so a run under a new prompt never overwrites an earlier one."""
    return links.with_name(f"{links.stem}.entities.{re.sub(r'[^A-Za-z0-9._-]', '_', model)}.{QUESTION.version}.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--links", required=True, help="links file under --root")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="count what would be asked")
    mode.add_argument("--model")
    args = parser.parse_args(argv)
    path = args.root / args.links
    raw = path.read_bytes()
    slots = json.loads(raw)
    if args.dry_run:
        work = requests(slots)
        print(f"{len(work)} request(s) for {sum(len(o) for _, o, _ in work)} use(s), less those already cached.")
        return 0
    client, model, _ = llm_arm.client_for(args.model)
    result = name(slots, client, model, llm_arm.CACHE / QUESTION.family)
    kinds = Counter(answer["kind"] for links in result["entities"].values() for answer in links.values())
    out = entities_path(path, model)
    out.write_text(json.dumps({"prompt_version": QUESTION.version, "model": model, "code_tag": arm_tags.tag("name_entities"),
                               "links": path.name, "links_sha256": hashlib.sha256(raw).hexdigest(),
                               "missing": result["missing"], "counts": dict(sorted(kinds.items())),
                               "entities": result["entities"]}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{result['requests']} request(s). Kinds: {json.dumps(dict(sorted(kinds.items())))}")
    split = spellings_split(slots, result["entities"])
    if split:
        print(f"{len(split)} written name(s) got more than one business across filings, so their links meet on different "
              f"nodes, such as {', '.join(sorted(split)[:5])}.")
    if result["missing"]:
        print(f"Partial: {result['missing']} link(s) got no answer and load under the name written. Run again to ask again.")
    print(f"Entities: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
