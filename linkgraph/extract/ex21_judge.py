"""Ask a model the two questions EX-21 extraction reads from cache: which line endings are jurisdictions, and which lines
of each exhibit name no entity.

    python -m linkgraph.extract.ex21_judge --dry-run
    python -m linkgraph.extract.ex21_judge --model SPEC [--price-as PROFILE] --budget USD

Every EX-21 of the pinned filings is read. An ending is the text after a line's last ISO 20275 legal form
(`reference.legal_forms`), or the last few words of a line with no form and no known place, and the last cell of a table
row; each distinct ending that is no CLDR place nor judged already is asked once. Each exhibit's numbered lines are
asked once. Answers go to `subsidiaries.JUDGED`, one folder per question, with the model named in the folder, so
extraction reads that model's answers and no other. The run stops before a request that could pass --budget.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator, Sequence

from ..llm import judge
from ..llm.model import PROFILES, ModelClient, Profile
from ..reference import legal_forms
from ..reference import places as cldr
from . import subsidiaries as ex21

# The most words of a line with no legal form sent as an ending: "People's Republic of China".
ENDING_WORDS = 4
_WORD = re.compile(r"\S+")


def _key(word: str) -> str:
    return re.sub(r"[^a-z0-9&]", "", word.lower())


def _bare(text: str) -> str:
    return text.strip(" ,").lstrip("(").rstrip(")").strip(" ,")


def after_legal_form(line: str, forms: frozenset[tuple[str, ...]], longest: int) -> str | None:
    """The text after the line's last legal form, "" where the line ends in one, or None where it has none."""
    words = list(_WORD.finditer(line))
    keys = [_key(w.group()) for w in words]
    for end in range(len(words), 0, -1):
        if any(tuple(k for k in keys[end - n:end] if k) in forms for n in range(min(longest, end), 0, -1)):
            return _bare(line[words[end - 1].end():])
    return None


def endings(line: str, places: ex21.Places, forms: frozenset[tuple[str, ...]], longest: int) -> list[str]:
    """The endings of a line that may be a jurisdiction no known place covers, for judgement."""
    text = ex21.unmarked(line).strip()
    if not ex21._named(text) or ex21.ASIDE.search(text):
        return []
    after = after_legal_form(text, forms, longest)
    if after is not None:
        return [after] if after and ex21._named(after) and not places.is_place(after) else []
    if ex21._split(text, places)[1]:
        return []
    words = text.split()
    found = [_bare(" ".join(words[-n:])) for n in range(1, min(ENDING_WORDS, len(words) - 1) + 1)]
    return [e for e in found if ex21._named(e)]


def exhibit_endings(read: Any, places: ex21.Places, forms: frozenset[tuple[str, ...]], longest: int) -> list[str]:
    found = [cells[-1] for rows in ex21.table_rows(read) for cells, _ in rows
             if ex21._named(cells[-1]) and not places.is_place(cells[-1])]
    for line in ex21.text_lines(read):
        found.extend(endings(line, places, forms, longest))
    return list(dict.fromkeys(found))


def exhibit_reads(root: Path) -> Iterator[Any]:
    """The reading of every exhibit after the 10-K in each pinned filing, as `annotation/corpus_links` reads them."""
    from .. import pipeline
    from ..annotation.check_relations import pinned_slots
    for entry in pinned_slots(root).values():
        for exhibit in entry["documents"][1:]:
            yield pipeline.read_document((root / exhibit["path"]).read_bytes(), exhibit["name"], "10-K", sections=False)


def to_ask(reads: Iterable[Any], places: ex21.Places, forms: frozenset[tuple[str, ...]], longest: int) -> tuple[list[str], list[str]]:
    """The distinct endings and exhibit texts to judge."""
    found_endings: dict[str, None] = {}
    texts: dict[str, None] = {}
    for read in reads:
        found_endings.update(dict.fromkeys(exhibit_endings(read, places, forms, longest)))
        text, lines = ex21.judged_text(read)
        if lines:
            texts[text] = None
    return list(found_endings), list(texts)


def _name_model(folder: Path, model: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ex21.MODEL_FILE).write_text(model + "\n", encoding="utf-8")


def ask_both(endings_: list[str], texts: list[str], client: ModelClient, model: str, price: Profile, budget: float,
             folder: Path = ex21.JUDGED) -> dict[str, judge.Asked]:
    """Both questions, endings first, within one budget; each question's folder then names `model` as the
    one read, where it gave any answer."""
    asked = {}
    remaining = budget
    for question, inputs in ((ex21.JURISDICTION_QUESTION, endings_), (ex21.LINES_QUESTION, texts)):
        where = folder / question.family
        asked[question.family] = result = judge.ask(question, inputs, client, model, price, remaining, where)
        remaining -= result.spent_usd
        # A run that got no answer leaves the model read as it was, so a run with no budget unreads nothing.
        if any(answer is not None for answer in result.answers.values()):
            _name_model(where, model)
    return asked


def main(argv: Sequence[str] | None = None) -> int:
    from ..annotation.check_relations import ROOT
    from . import llm_arm
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="count what would be asked")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    parser.add_argument("--root", type=Path, default=ROOT, help="the folder holding the pinned manifests and filings")
    args = parser.parse_args(argv)
    table = legal_forms.table()
    places = ex21.reading_of(cldr.names()).places
    endings_, texts = to_ask(exhibit_reads(args.root), places, table.endings, table.longest)
    print(f"{len(endings_)} distinct endings and {len(texts)} exhibits to judge, less those already cached.")
    if args.dry_run:
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    for family, result in ask_both(endings_, texts, client, model, price, args.budget).items():
        answered = sum(answer is not None for answer in result.answers.values())
        print(f"{family}: {answered} answered, {result.requests} asked now, {result.unasked} left for lack of budget, "
              f"${result.spent_usd:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
