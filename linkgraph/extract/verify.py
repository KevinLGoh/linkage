"""Semantic check: a model reads each extracted link's passage and says whether the passage states the link as claimed.

    python3 -m linkgraph.extract.verify SHEET (--predictions FILE | --rules) --dry-run
    python3 -m linkgraph.extract.verify SHEET (--predictions FILE | --rules) --model SPEC [--price-as PROFILE] --budget USD

The source check already proves each quote is in its passage; a real quote can still be misread. For every claim the
model gives a verdict: supported, wrong_counterparty, wrong_role (with the role the passage gives), wrong_status (with the
status the passage supports) or not_stated. A claim is kept if supported, or if wrong_role or wrong_status with the
correction applied; the rest are dropped. A correction must name a role or status from the fixed lists other than the
claim's own, or the verdict is a failure: a model that rejects a role but can name no other has not shown it wrong.
Each verdict also says which way the passage has goods or services go between the issuer and the counterparty (`flow`).
A customer is one the issuer's goods go to and a supplier one the issuer's inputs come from, so a verdict that leaves a
customer or supplier role standing against its own flow, or swaps customer and supplier with no flow stated, is a failure.
Each verdict also gives the counterparty's kind: a company the passage names, a company it describes without naming, or
not a company at all (`kind`). A company is defined by what it is, a business that makes or sells goods or services for
profit, and the code acts on the field: a claim whose counterparty is not a company is dropped whatever its verdict, and
the graph hides links to unnamed companies too (store/temporal.py).
The model is never asked for its confidence, and only its verdict on the stated claim is used.

All the claims on one passage go in one request, and several passages share a request, each claim tagged with its passage
and claim numbers. A claim whose verdict is missing, malformed or contradictory is a failure and is dropped, never taken
as supported. Verdicts are cached per passage by prompt version, model, passage and claims, and only when every claim on
the passage got a valid verdict, so a failed reply is asked again next run. The run stops before a request that could
take spending past --budget; claims it did not reach are dropped and counted as unverified. The output, with every
verdict and its reason beside the kept claims, goes to labels/runs/<sheet stem>/<arm>_<model>_<code tag>.verified.json, the
tag from extract/arm_tags.py."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from ..annotation.check_relations import DEFAULT_SHEET, ROLES, STATUSES, read_sheet
from ..llm.judge import prompt_version
from ..llm.model import (END, PROFILES, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, cost_usd, priced_models,
                         user)
from . import arm_tags, llm_arm

SUPPORTED, WRONG_ROLE, WRONG_STATUS = "supported", "wrong_role", "wrong_status"
VERDICTS = (SUPPORTED, "wrong_counterparty", WRONG_ROLE, WRONG_STATUS, "not_stated")
# The verdicts that carry a correction: the claim field corrected, the reply field that gives it and the values allowed.
CORRECTIONS = {WRONG_ROLE: ("role", "corrected_role", ROLES), WRONG_STATUS: ("status", "corrected_status", STATUSES)}
# Which way the passage has goods or services go, and the supply role each direction makes the counterparty.
TO_COUNTERPARTY, TO_ISSUER, NO_FLOW = "issuer_to_counterparty", "counterparty_to_issuer", "not_stated"
FLOWS = (TO_COUNTERPARTY, TO_ISSUER, NO_FLOW)
FLOW_ROLE = {TO_COUNTERPARTY: "customer", TO_ISSUER: "supplier"}
# What the counterparty is: one business the passage names, one it describes without naming, or anything else.
COMPANY, UNNAMED_COMPANY, NOT_A_COMPANY = "company", "unnamed_company", "not_a_company"
KINDS = (COMPANY, UNNAMED_COMPANY, NOT_A_COMPANY)
FIELDS = ("counterparty", "role", "status", "exposure", "quote")
SYSTEM = """You check claims an extractor made from numbered passages of a company's SEC filing. Each claim says that a
counterparty has a business relationship with the filing company (the issuer). Judge each claim only from its own passage.
Never use what you know about these companies from elsewhere, and do not judge whether the claim is likely or important:
only whether its passage states it.

A claim gives:
- counterparty: the other company's name, or "unnamed" when the passage gives no name
- role: what the counterparty is to the issuer: customer (buys from the issuer, including a distributor or contract
  manufacturer that buys from it), supplier (sells to the issuer, including a foundry or subcontractor that makes,
  assembles or tests its products), subsidiary, parent, competitor or partner
- status, as of the period the filing covers: current, past (only an earlier period is described), terminated (the passage
  says the relationship ended), proposed (an agreement not yet completed), negated (the passage says there is no such
  relationship) or unclear. Where the passage gives figures for several years, the most recent decides; a figure given only
  for an earlier year is past.
- quote: the words the extractor cited. The exposure is not checked.

First give each claim's flow: which way the passage has goods or services go between the issuer and the counterparty.
- issuer_to_counterparty: the issuer's products or services go to the counterparty, whoever then uses or resells them;
  revenue, sales or receivables from the counterparty, or revenue made through it, say this
- counterparty_to_issuer: the counterparty's products or services go to the issuer, such as wafers it makes, products it
  assembles or tests for the issuer, or anything the issuer buys or pays it for
- not_stated: the passage says neither

Next give each claim's kind: what the counterparty is, as the passage presents it. A company here is one business
enterprise: a firm that makes or sells goods or services for profit.
- company: the passage names one company
- unnamed_company: the passage refers to one company without naming it, or names it only by a letter, number or rank
- not_a_company: anything else, including any organisation that is not run for profit, anything that is not an
  organisation at all, and two or more firms counted together

Then give each claim one verdict:
- supported: the passage states this relationship with this counterparty, in this role and with this status
- wrong_counterparty: the passage states such a relationship, but with another company, or the counterparty is the issuer
  itself
- wrong_role: the counterparty is right, but the passage gives it another of the roles above, such as a supplier recorded
  as a customer; give that role as corrected_role
- wrong_status: the counterparty and role are right but the status is not; give the status the passage supports as
  corrected_status
- not_stated: the passage does not state a relationship between the issuer and this counterparty

If more than one applies, give the first in this order: not_stated, wrong_counterparty, wrong_role, wrong_status. A shorter
or longer form of the same name (without "Inc.", or only its first words) is the same company. "unnamed" is right when the
passage describes the counterparty without naming it. In a table, the first part is the sentence that introduces it and
" || " separates its rows.

Give a reason in one short line, citing the passage's words. Call record_verdicts once, with one verdict for every claim,
each with its passage and claim numbers."""
TOOL = {
    "name": "record_verdicts",
    "description": "Record one verdict for every claim on every passage.",
    "input_schema": {"type": "object", "required": ["verdicts"], "properties": {"verdicts": {"type": "array", "items": {
        "type": "object", "required": ["passage", "claim", "flow", "kind", "verdict", "reason"],
        "properties": {"passage": {"type": "integer"}, "claim": {"type": "integer"},
                       "flow": {"type": "string", "enum": list(FLOWS)},
                       "kind": {"type": "string", "enum": list(KINDS)},
                       "verdict": {"type": "string", "enum": list(VERDICTS)},
                       "corrected_role": {"type": "string", "enum": sorted(ROLES),
                                          "description": "only with wrong_role: the role the passage gives"},
                       "corrected_status": {"type": "string", "enum": sorted(STATUSES),
                                            "description": "only with wrong_status: the status the passage supports"},
                       "reason": {"type": "string"}}}}}},
}
# The prompt and the tool name the version, so an edit to either can never reuse answers given to the old wording.
PROMPT_VERSION = prompt_version("verify", SYSTEM, TOOL)
BATCH_SIZE = 10                  # passages per request
MAX_CLAIMS = 40                  # claims per request, so every verdict fits in the reply
OUTPUT_PER_CLAIM = 60            # for the dry run: a verdict and its one-line reason
MAX_OUTPUT_PER_CLAIM = 150
MAX_OUTPUT_BASE = 200
Claims = dict[str, list[dict[str, str]]]


def passage_text(row: dict[str, str], claims: list[dict[str, str]]) -> str:
    """What the model sees for one passage: never the sheet's labels or notes."""
    lines = [f"claim {i}: " + json.dumps({k: c[k] for k in ("counterparty", "role", "status", "quote")}, ensure_ascii=False)
             for i, c in enumerate(claims, 1)]
    return llm_arm.prompt_text(row) + "\n\nClaims:\n" + "\n".join(lines)


def batch_text(batch: list[tuple[dict[str, str], list[dict[str, str]]]]) -> str:
    return "\n\n".join(f"[{i}] {passage_text(row, claims)}" for i, (row, claims) in enumerate(batch, 1))


def batches(work: list[tuple[dict[str, str], list[dict[str, str]]]], size: int = BATCH_SIZE,
            max_claims: int = MAX_CLAIMS) -> list[list[tuple[dict[str, str], list[dict[str, str]]]]]:
    """Passages in order, up to `size` and `max_claims` a request; a passage with more claims than that goes alone."""
    out: list[list[tuple[dict[str, str], list[dict[str, str]]]]] = []
    for item in work:
        if out and len(out[-1]) < size and sum(len(c) for _, c in out[-1]) + len(item[1]) <= max_claims:
            out[-1].append(item)
        else:
            out.append([item])
    return out


def fixed_tokens() -> int:
    return llm_arm.estimate_tokens(SYSTEM) + llm_arm.estimate_tokens(json.dumps(TOOL))


def max_output(batch: list[tuple[dict[str, str], list[dict[str, str]]]]) -> int:
    # Never below llm_arm's limit for one passage: a model that bills reasoning as output needs room before the call.
    return max(llm_arm.MAX_OUTPUT, MAX_OUTPUT_BASE + MAX_OUTPUT_PER_CLAIM * sum(len(c) for _, c in batch))


def claims_for(rows: list[dict[str, str]], predictions: Claims) -> list[tuple[dict[str, str], list[dict[str, str]]]]:
    """The sheet's passages that carry claims, each claim cut to the five fields a predictions file holds."""
    return [(row, [{k: str(c[k]) for k in FIELDS} for c in predictions[row["row_id"]]])
            for row in rows if row["frame"] != "ex21" and predictions.get(row["row_id"])]


def dry_run(rows: list[dict[str, str]], predictions: Claims, size: int = BATCH_SIZE,
            models: tuple[str, ...] | None = None) -> dict[str, Any]:
    # Each request costed alone: a model with a long-prompt rate bills by each request's own length.
    work = claims_for(rows, predictions)
    requests = [Tokens(input=fixed_tokens() + llm_arm.estimate_tokens(batch_text(b)), output=OUTPUT_PER_CLAIM * sum(len(c) for _, c in b))
                for b in batches(work, size)]
    return {"passages": len(work), "claims": sum(len(c) for _, c in work), "requests": len(requests),
            "input_tokens": sum(t.input for t in requests), "output_tokens": sum(t.output for t in requests),
            "cost_usd": {m: round(sum(cost_usd(PROFILES[m], t) or 0.0 for t in requests), 4) for m in models or priced_models()}}


def cache_key(model: str, row: dict[str, str], claims: list[dict[str, str]]) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}\0{model}\0{passage_text(row, claims)}".encode()).hexdigest()


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_verdicts(answer: Any, batch: list[tuple[dict[str, str], list[dict[str, str]]]]) -> list[list[dict[str, str] | None]]:
    """For each passage in the batch, each claim's verdict, or None where it is missing, malformed, contradicted by another
    verdict for the same claim, a correction that names no other allowed value, or a supply role against its own flow
    (`consistent`). Verdicts for passages or claims that do not exist are ignored."""
    found: dict[tuple[int, int], set[tuple[str, str, str, str, str]]] = {}
    for v in answer if isinstance(answer, list) else []:
        if not isinstance(v, dict):
            continue
        passage, claim = _number(v.get("passage")), _number(v.get("claim"))
        if passage is None or claim is None:
            continue
        verdict = v.get("verdict") if isinstance(v.get("verdict"), str) else None
        corrected = (v.get(CORRECTIONS[verdict][1]) or "") if verdict in CORRECTIONS else ""
        flow, kind = v.get("flow"), v.get("kind")
        if verdict not in VERDICTS or not isinstance(corrected, str) or flow not in FLOWS or kind not in KINDS:
            found.setdefault((passage, claim), set()).add(("", "", "", "", ""))
            continue
        found.setdefault((passage, claim), set()).add((verdict, corrected, flow, kind, str(v.get("reason", ""))))
    out: list[list[dict[str, str] | None]] = []
    for p, (_, claims) in enumerate(batch, 1):
        mine: list[dict[str, str] | None] = []
        for c, claim in enumerate(claims, 1):
            given = found.get((p, c), set())
            # Two copies of one verdict differing only in the reason agree; differing verdicts do not.
            outcomes = {(verdict, corrected, flow, kind) for verdict, corrected, flow, kind, _ in given}
            verdict, corrected, flow, kind = next(iter(outcomes)) if len(outcomes) == 1 else ("", "", "", "")
            valid = verdict in VERDICTS and (verdict not in CORRECTIONS or (corrected in CORRECTIONS[verdict][2]
                                                                            and corrected != claim[CORRECTIONS[verdict][0]]))
            valid = valid and consistent(claim["role"], verdict, corrected, flow)
            reason = next(r for v, k, f, n, r in sorted(given) if (v, k, f, n) == (verdict, corrected, flow, kind)) if valid else ""
            mine.append(outcome(verdict, corrected, reason, flow, kind) if valid else None)
        out.append(mine)
    return out


def consistent(role: str, verdict: str, corrected: str, flow: str) -> bool:
    """Whether a verdict that leaves the link standing agrees with its own flow: a customer is one the issuer's goods go
    to, a supplier one its inputs come from. Swapping customer and supplier needs a stated flow, since that is what shows
    the claimed direction wrong."""
    if verdict not in (SUPPORTED, WRONG_ROLE, WRONG_STATUS):
        return True
    standing = corrected if verdict == WRONG_ROLE else role
    if standing in FLOW_ROLE.values() and flow in FLOW_ROLE and FLOW_ROLE[flow] != standing:
        return False
    return not (verdict == WRONG_ROLE and {role, corrected} == set(FLOW_ROLE.values()) and flow == NO_FLOW)


def outcome(verdict: str, corrected: str = "", reason: str = "", flow: str = "", kind: str = "") -> dict[str, str]:
    """A verdict as stored and cached: every correction field present, empty unless this verdict corrects it."""
    return {"verdict": verdict, "flow": flow, "kind": kind,
            **{field: corrected if verdict == name else "" for name, (_, field, _) in CORRECTIONS.items()}, "reason": reason}


def applied(claim: dict[str, str], verdict: dict[str, str]) -> dict[str, str] | None:
    """The claim as kept, or None when it is dropped. A counterparty that is not a company is never kept; an unnamed
    company is, since the labelled sheets count unnamed customers."""
    if verdict.get("kind") == NOT_A_COMPANY:
        return None
    if verdict["verdict"] == SUPPORTED:
        return dict(claim)
    if verdict["verdict"] in CORRECTIONS:
        field, reply, _ = CORRECTIONS[verdict["verdict"]]
        return {**claim, field: verdict[reply]}
    return None


def verify(rows: list[dict[str, str]], predictions: Claims, client: ModelClient, model: str, price: Profile, budget: float,
           cache: Path = llm_arm.CACHE, size: int = BATCH_SIZE) -> dict[str, Any]:
    """Kept claims for every passage on the sheet (empty where none survive), each claim's verdict with its reason, the
    requests made and their cost. `failed` and `unverified` count claims: those without a valid verdict, and those not
    asked about because the budget ran out. Both are dropped, so a run with either is partial."""
    if not price.priced:
        raise SystemExit(f"{model}: no prices known, so --budget cannot be enforced. Pass --price-as with a profile in llm/model.py.")
    cache.mkdir(parents=True, exist_ok=True)
    work = claims_for(rows, predictions)
    verdicts: dict[str, list[dict[str, str] | None]] = {}
    to_ask = []
    for row, claims in work:
        path = cache / f"{cache_key(model, row, claims)}.json"
        if path.exists():
            verdicts[row["row_id"]] = json.loads(path.read_text(encoding="utf-8"))["verdicts"]
        else:
            to_ask.append((row, claims))
    spent, requests, stopped = 0.0, 0, False
    for batch in batches(to_ask, size):
        limit = max_output(batch)
        estimate = Tokens(input=fixed_tokens() + llm_arm.estimate_tokens(batch_text(batch)), output=limit)
        if stopped or spent + (cost_usd(price, estimate) or 0.0) > budget:
            if not stopped:
                print(f"Stopped before the batch starting {batch[0][0]['row_id']}: it could pass the budget of ${budget:.2f}.")
            stopped = True
            continue
        turn = client.turn(TurnRequest(model=model, system=SYSTEM, tools=[TOOL], history=[user(batch_text(batch))],
                                       max_output_tokens=limit), Callbacks())
        spent += cost_usd(price, turn.tokens) or 0.0
        requests += 1
        call = next((c for c in turn.tool_calls if c.name == TOOL["name"]), None)
        # The adapter does not force the tool, so a reply without the call fails every claim in the batch, uncached. A
        # reply that has the call stops with TOOL_CALLS; one cut off at the output limit is a failure even if it parsed.
        if call is None or call.input is None or turn.stop not in (END, TOOL_CALLS) or turn.notes.get("finish_reason") == "length":
            for row, claims in batch:
                verdicts[row["row_id"]] = [None] * len(claims)
            continue
        key = hashlib.sha256(batch_text(batch).encode()).hexdigest()
        for (row, claims), mine in zip(batch, parse_verdicts(call.input.get("verdicts"), batch)):
            verdicts[row["row_id"]] = mine
            if all(mine):
                entry = {"prompt_version": PROMPT_VERSION, "model": model, "row_id": row["row_id"], "claims": claims,
                         "verdicts": mine, "request_sha256": key, "request_passages": len(batch), "request_tokens": vars(turn.tokens)}
                (cache / f"{cache_key(model, row, claims)}.json").write_text(json.dumps(entry, indent=1) + "\n", encoding="utf-8")
    kept: Claims = {r["row_id"]: [] for r in rows if r["frame"] != "ex21"}
    audit: dict[str, list[dict[str, str]]] = {}
    failed = unverified = 0
    for row, claims in work:
        given = verdicts.get(row["row_id"])
        unverified += len(claims) if given is None else 0
        failed += 0 if given is None else sum(v is None for v in given)
        audit[row["row_id"]] = []
        for claim, verdict in zip(claims, given or [None] * len(claims)):
            judged = verdict or outcome("failed" if given is not None else "unverified")
            audit[row["row_id"]].append({**claim, **judged})
            kept_claim = applied(claim, verdict) if verdict else None
            # A correction can turn a claim into one already kept on the passage; the passage states it once.
            if kept_claim and kept_claim not in kept[row["row_id"]]:
                kept[row["row_id"]].append(kept_claim)
    return {"predictions": kept, "verdicts": audit, "claims": sum(len(c) for _, c in work), "requests": requests,
            "spent_usd": round(spent, 4), "failed": failed, "unverified": unverified}


def load_predictions(path: Path) -> Claims:
    saved = json.loads(path.read_text(encoding="utf-8"))
    return saved.get("predictions", saved)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--predictions", type=Path, help="a saved run to verify, such as runs/<sheet>/hybrid_....json")
    source.add_argument("--rules", action="store_true", help="verify the live rules arm")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE, help="passages per request")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.rules:
        from ..annotation.score_relations import rules_predictor
        predictions = {r["row_id"]: [vars(c) for c in rules_predictor(r)] for r in rows if r["frame"] != "ex21"}
        arm = "rules"
    else:
        predictions, arm = load_predictions(args.predictions), args.predictions.stem
        if predictions and not {r["row_id"] for r in rows} & set(predictions):
            raise SystemExit(f"{args.predictions}: none of its rows is on {args.sheet}")
    if args.dry_run:
        print(json.dumps(dry_run(rows, predictions, args.batch_size), indent=1))
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = verify(rows, predictions, client, model, price, args.budget, llm_arm.CACHE, args.batch_size)
    # The model and the code are in the name, so a run with another of either never overwrites this one.
    code = arm_tags.tag("verify_rules" if args.rules else "verify")
    out = llm_arm.run_path(args.sheet, f"{arm}_{model}_{code}.verified")
    out.write_text(json.dumps({"prompt_version": PROMPT_VERSION, "model": model, "source": str(args.predictions or "rules"),
                               "predictions": result["predictions"], "verdicts": result["verdicts"]}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    counts: dict[str, int] = {}
    for claims in result["verdicts"].values():
        for claim in claims:
            counts[claim["verdict"]] = counts.get(claim["verdict"], 0) + 1
    print(f"{result['claims']} claim(s), {result['requests']} request(s), ${result['spent_usd']}. Verdicts: {json.dumps(counts)}")
    if result["failed"] or result["unverified"]:
        print(f"Partial: {result['failed']} claim(s) failed and {result['unverified']} unverified were dropped; scoring this file "
              "understates recall. Run again to ask about them; verdicts already given are cached.")
    print(f"Verified predictions: {out}\nScore them with: python3 -m linkgraph.annotation.score_relations {args.sheet} --predictions {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
