"""Ask a model which registrant each mention means, for the mentions resolve_semis cannot resolve by name, short form or
prefix: the judgement its last layer reads from cache.

    python -m linkgraph.annotation.resolve_judge --dry-run
    python -m linkgraph.annotation.resolve_judge --model SPEC [--price-as PROFILE] --budget USD

Each mention of semis_links.json outside the holdout, and each row of the judged sheet, that resolve_semis leaves with
candidates sharing its first word is asked once (`resolve_semis.QUESTION`), with its passages from its first filing and its candidates' dated names. Answers
go to the question's folder under llm_cache, with the model named in the folder, so resolve_semis reads that model's
answers and no other. The run stops before a request that could pass --budget.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Iterable, Mapping, Sequence

from ..llm import judge
from ..llm.model import PROFILES, ModelClient, Profile
from . import resolve_semis


def to_ask(entries: Iterable[tuple[tuple[str, ...], Mapping[str, Any]]], names: Mapping[tuple[str, ...], set[str]],
           past: set[str] | frozenset[str] = frozenset(), listed: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """The judgement inputs of the mentions the other layers leave awaiting judgement, each resolved on its own as
    `resolve_semis.resolve` reads it, so a sheet row asks under the text `resolve_semis --score` will look up."""
    defined_in = resolve_semis.filing_definitions()
    inputs = set()
    for key, entry in entries:
        (row,) = resolve_semis.resolve({key: dict(entry)}, dict(names), past, listed, defined_in=defined_in, judged={})
        question = resolve_semis.judgement_of(entry, resolve_semis._matchable(key), names, past, listed)
        if row["basis"] == "awaiting judgement" and question is not None:
            inputs.add(question[0])
    return sorted(inputs)


def ask(inputs: Sequence[str], client: ModelClient, model: str, price: Profile, budget: float) -> judge.Asked:
    """Asks what is not cached, then names `model` in the folder as the one resolve_semis reads."""
    where = resolve_semis.judgement_folder()
    asked = judge.ask(resolve_semis.QUESTION, inputs, client, model, price, budget, where)
    (where / resolve_semis.MODEL_FILE).write_text(model + "\n", encoding="utf-8")
    return asked


def main(argv: Sequence[str] | None = None) -> int:
    from ..extract import llm_arm
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="count what would be asked")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    parser.add_argument("--no-past-registrants", action="store_false", dest="past_registrants",
                        help="exclude registrants outside today's tickers and the corpus, as resolve_semis does")
    args = parser.parse_args(argv)
    if not (resolve_semis.NAMES / "cik-lookup-data.txt").exists():
        raise SystemExit("Run resolve_semis --fetch first: SEC's name lists are not saved yet.")
    past = resolve_semis.past_registrants(resolve_semis._pool()) if args.past_registrants else set()
    names = resolve_semis._candidate_names(past)
    found = resolve_semis.mentions()
    # The judged sheet's rows too: rows judged apart can share a key, and each is scored on its own name and date.
    rows = resolve_semis.read_sheet(resolve_semis.SHEET) if resolve_semis.SHEET.exists() else []
    entries = [*found.items(), *(resolve_semis.sheet_entry(row, found) for row in rows)]
    inputs = to_ask(entries, names, past, resolve_semis._listed())
    print(f"{len(inputs)} mention(s) to judge, less those already cached.")
    if args.dry_run:
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = ask(inputs, client, model, price, args.budget)
    answered = sum(answer is not None for answer in result.answers.values())
    print(f"{answered} answered, {result.requests} asked now, {result.unasked} left for lack of budget, ${result.spent_usd:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
