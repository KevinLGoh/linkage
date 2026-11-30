"""Hybrid arm: the rules read every passage, and the model reads only those the rules leave unsettled, several to a request.

    python3 -m linkgraph.extract.hybrid --dry-run [SHEET]
    python3 -m linkgraph.extract.hybrid --model SPEC [--price-as PROFILE] --budget USD [SHEET]

A passage goes to the model when it mentions a customer, distributor, supplier or foundry, gives a share or a status word,
and either the rules found no name in it or it has a status word the rules may misread ("terminated", "previously",
"proposed"). A customer table the rules found no firm in goes too. It also goes when a sentence names firms the rules did not claim, either beside ones they did (a list read in
part) or in a sentence about foundries, wafers, subcontractors or purchases, or in a sentence about rivals or partners ("compete",
"joint venture", "partnership") naming two firms the rules did not claim, or one with a legal suffix. A rival or partner the rules
found does not count as settling a share passage. For such a passage the model's answer replaces the rules'; everywhere else the rules' answer stands. Routed
passages are sent BATCH_SIZE at a time, so the fixed instructions are paid once per batch rather than once per passage.
Answers are cached per batch, and quotes are checked against their own passage, as in llm_arm."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from ..annotation.check_relations import DEFAULT_SHEET, read_sheet
from ..annotation.measure_semis import PERCENT
from ..annotation.score_relations import rules_predictor, same_firm
from ..llm.judge import prompt_version
from ..llm.model import (END, PROFILES, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, cost_usd, priced_models,
                         user)
from . import arm_tags, llm_arm, rules

BATCH_SIZE = 15
BATCH_MAX_OUTPUT = 8000          # many models write at most this much in one reply
OUTPUT_PER_PASSAGE = llm_arm.OUTPUT_GUESS
CUE = re.compile(r"\bcustomers?\b|\bdistributors?\b|\bfoundr(?:y|ies)\b|\bsuppliers?\b|\bsubcontract\w*|\bsole[- ]source"
                 r"|\bsingle[- ]source|\brely on\b|\bdepends? on\b", re.IGNORECASE)
STATUS = re.compile(r"\bterminat|\bno longer\b|\bceased\b|\bpreviously\b|\bformerly\b|\bpropos|\bpending\b|\bno (?:single )?customer\b",
                    re.IGNORECASE)
SYSTEM = llm_arm.SYSTEM.replace("You read one passage", "You read several numbered passages").replace(
    "Call record_relationships once.",
    "Give each relationship the number of the passage it comes from, and quote only that passage. Call record_relationships once, "
    "for all the passages together.")
TOOL = json.loads(json.dumps(llm_arm.TOOL))
_item = TOOL["input_schema"]["properties"]["relationships"]["items"]
_item["properties"]["passage"] = {"type": "integer"}
_item["required"] = ["passage", *_item["required"]]
# The prompt and the tool name the version, so an edit to either can never reuse answers given to the old wording.
PROMPT_VERSION = prompt_version("relations_batch", SYSTEM, TOOL)


# A sentence about supply strong enough that a firm it names, and the rules missed, is worth the model's reading.
SUPPLY = re.compile(r"\bfoundr(?:y|ies)\b|\bwafers?\b|\bsubcontract\w*|\bassembly and test\b|\bcontract manufactur\w*"
                    r"|\bsole[- ]source|\bsingle[- ]source|\bpurchased?\b[^.]{0,60}\bfrom\b", re.IGNORECASE)
LEGAL_SUFFIX = re.compile(r"\b(?:Inc|Corp|Corporation|Ltd|Limited|LLC|plc|Co|Company|GmbH|AG|N\.V|S\.A)\b\.?")
NAME_SPAN = re.compile(rules.NAME)
SUPPLY_ROLES = ("customer", "supplier")
# A sentence about rivals or partners; "Partnership" capitalised is an entity's name, as in Broadcom's operating partnership.
PROSE_CUE = re.compile(r"\bcompet(?:e|es|ed|ing|itors?)\b|\bcompetition from\b|\bjoint ventures?\b|\b(?-i:partner(?:ship|ships|ed))\b"
                       r"|\balliances?\b|\bcollaborat(?:e|ed|ion|ions)\b", re.IGNORECASE)
# What reads as a firm-like name in such a sentence but is not one: titles ("the Merger Agreement"), dates ("On April"),
# acronyms for products or units ("NAND", "ATMP JVs"), and the start of a sentence the splitter kept ("Inc. We").
NOT_A_FIRM = re.compile(r"\b(?:Agreement|Merger|Plan|Report|Rule|Factors?|Acquisition|Amendment|Commission|Act|Partnership|January|February"
                        r"|March|April|May|June|July|August|September|October|November|December)\b|^[A-Z0-9&-]+(?:\s+[A-Z0-9&-]+)*$|^(?:Inc|Ltd|Corp|Co)\b")
# The all-capitals test matches each string one way only; "(?:[A-Z0-9&-]+\s*)+$" could split a run of capitals in
# exponentially many ways, and hung the corpus pass on one long capitalised name.


def firm_like(name: str) -> bool:
    words = [w for w in name.split() if w not in ("of", "and", "&")]
    return bool(LEGAL_SUFFIX.search(name) or (len(words) >= 2 and all(w[0].isupper() for w in words))
                or re.fullmatch(r"[A-Z]{3,}", name))


def unclaimed(sentence: str, candidates: list[Any], issuer: str = "") -> list[str]:
    """Firm-like names in the sentence that no candidate accounts for, other than the issuer's own."""
    own = issuer.lower().split()[0] if issuer else ""
    return [name for span in NAME_SPAN.finditer(sentence) for name in rules._names(span.group(0))
            if firm_like(name) and not (own and name.lower().split()[0] == own)
            and not any(same_firm(name, c.counterparty) for c in candidates)]


def routed(text: str, candidates: list[Any], issuer: str = "") -> bool:
    """A share or status passage the rules found no customer or supplier in, or one with a status word; or a sentence where the
    rules named some customers or suppliers but not other firms; or a supply sentence naming a firm the rules missed; or a
    sentence about rivals or partners naming firms the rules missed, two of them or one with a legal suffix, so that a stray
    capitalised phrase beside "competitive" does not send it."""
    supply = [c for c in candidates if c.role in SUPPLY_ROLES]
    if CUE.search(text) and (PERCENT.search(text) or STATUS.search(text)) and (not supply or STATUS.search(text)):
        return True
    for sentence in rules.SENTENCE_END.split(text):
        missed = unclaimed(sentence, candidates, issuer)
        if missed and (any(c.quote == sentence.strip() for c in supply) or SUPPLY.search(sentence)):
            return True
        firms = [name for name in missed if not NOT_A_FIRM.search(name)]
        if PROSE_CUE.search(sentence) and (len(firms) >= 2 or any(LEGAL_SUFFIX.search(name) for name in firms)):
            return True
    return False


def split(rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], dict[str, list[Any]]]:
    """The rows to send to the model, and the rules' predictions for every row. Tables are left to the rules."""
    predictions = {r["row_id"]: rules_predictor(r) for r in rows if r["frame"] != "ex21"}
    # A customer table the rules could not read row by row (firms under year columns, say) goes to the model whole.
    to_model = [r for r in rows if r["frame"] != "ex21" and (not predictions[r["row_id"]] if r["frame"] == "tables"
                                                             else routed(r["text"], predictions[r["row_id"]], r["issuer"]))]
    return to_model, predictions


def batches(rows: list[dict[str, str]], size: int = BATCH_SIZE) -> list[list[dict[str, str]]]:
    return [rows[i:i + size] for i in range(0, len(rows), size)]


def batch_text(batch: list[dict[str, str]]) -> str:
    return "\n\n".join(f"[{i}] {llm_arm.prompt_text(row)}" for i, row in enumerate(batch, 1))


def fixed_tokens() -> int:
    return llm_arm.estimate_tokens(SYSTEM) + llm_arm.estimate_tokens(json.dumps(TOOL))


def request_tokens(batch: list[dict[str, str]]) -> Tokens:
    return Tokens(input=fixed_tokens() + llm_arm.estimate_tokens(batch_text(batch)), output=OUTPUT_PER_PASSAGE * len(batch))


def dry_run(rows: list[dict[str, str]], models: tuple[str, ...] | None = None) -> dict[str, Any]:
    to_model, _ = split(rows)
    requests = [request_tokens(b) for b in batches(to_model)]
    return {"passages": sum(1 for r in rows if r["frame"] != "ex21"), "routed": len(to_model), "requests": len(requests),
            "input_tokens": sum(t.input for t in requests), "output_tokens": sum(t.output for t in requests),
            "cost_usd": {m: round(sum(cost_usd(PROFILES[m], t) or 0.0 for t in requests), 4) for m in models or priced_models()}}


def run(rows: list[dict[str, str]], client: ModelClient, model: str, price: Profile, budget: float,
        cache: Path = llm_arm.CACHE) -> dict[str, Any]:
    if not price.priced:
        raise SystemExit(f"{model}: no prices known, so --budget cannot be enforced. Pass --price-as with a profile in llm/model.py.")
    cache.mkdir(parents=True, exist_ok=True)
    to_model, rule_predictions = split(rows)
    predictions = {row_id: [vars(c) for c in found] for row_id, found in rule_predictions.items()}
    spent, requests, failed, dropped = 0.0, 0, 0, 0
    for batch in batches(to_model):
        key = hashlib.sha256(f"{PROMPT_VERSION}\0{model}\0{batch_text(batch)}".encode()).hexdigest()
        path = cache / f"{key}.json"
        if path.exists():
            answer = json.loads(path.read_text(encoding="utf-8"))
        else:
            estimate = request_tokens(batch)
            if spent + (cost_usd(price, Tokens(input=estimate.input, output=BATCH_MAX_OUTPUT)) or 0.0) > budget:
                print(f"Stopped before the batch starting {batch[0]['row_id']}: it could pass the budget of ${budget:.2f}.")
                break
            turn = client.turn(TurnRequest(model=model, system=SYSTEM, tools=[TOOL], history=[user(batch_text(batch))],
                                           max_output_tokens=BATCH_MAX_OUTPUT), Callbacks())
            spent += cost_usd(price, turn.tokens) or 0.0
            requests += 1
            call = next((c for c in turn.tool_calls if c.name == TOOL["name"]), None)
            # The adapter reports a reply with a tool call as stopping for TOOL_CALLS; a reply cut off (LENGTH) is a failure.
            if call is None or call.input is None or turn.stop not in (END, TOOL_CALLS):
                failed += 1
                continue        # the rules' answers stand for this batch, and the batch is asked again next run
            answer = {"prompt_version": PROMPT_VERSION, "model": model, "relationships": call.input.get("relationships"),
                      "tokens": vars(turn.tokens), "stop": turn.stop}
            path.write_text(json.dumps(answer, indent=1) + "\n", encoding="utf-8")
        found = answer["relationships"] if isinstance(answer["relationships"], list) else []
        for number, row in enumerate(batch, 1):
            mine = [r for r in found if isinstance(r, dict) and r.get("passage") == number]
            kept, lost = llm_arm.checked(mine, row["text"])
            dropped += lost
            predictions[row["row_id"]] = [vars(c) for c in kept]
    return {"predictions": predictions, "routed": len(to_model), "requests": requests, "spent_usd": round(spent, 4),
            "failed": failed, "dropped_quotes": dropped}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0)
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.dry_run:
        print(json.dumps(dry_run(rows), indent=1))
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = run(rows, client, model, price, args.budget)
    out = llm_arm.run_path(args.sheet, f"hybrid_{PROMPT_VERSION}_{model}_{arm_tags.tag('hybrid')}")
    out.write_text(json.dumps(result["predictions"], indent=1) + "\n", encoding="utf-8")
    print(f"{result['routed']} passage(s) routed, {result['requests']} request(s), ${result['spent_usd']}, {result['failed']} failed, "
          f"{result['dropped_quotes']} unsupported quote(s) dropped. Predictions: {out}\n"
          f"Score them with: python3 -m linkgraph.annotation.score_relations --predictions {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
