"""LLM arm of the extraction benchmark: the same passages as the rules arm, read by a model through one frozen prompt.

    python3 -m linkgraph.extract.llm_arm --dry-run [SHEET]                       # token and cost estimate; no requests
    python3 -m linkgraph.extract.llm_arm --model SPEC --budget USD [SHEET]       # run, cache, and save predictions

SPEC names an OpenAI-compatible endpoint, `openrouter:<model id>` or `ollama:<model>`; the key comes from that provider's
environment variable. A model with no profile in llm/model.py needs --price-as, a profile whose prices stand in for its own. Each answer is cached by prompt version, model and passage, so a rerun costs
nothing and the frozen run can be repeated. A relationship whose quote is not in the passage is dropped and counted: the
model may not add what the passage does not say. The run stops before a request that could take spending past --budget."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from ..annotation.check_relations import DEFAULT_SHEET, ROLES, ROOT, STATUSES, read_sheet
from ..annotation.check_truth import squeeze
from ..llm.judge import prompt_version
from ..llm.model import (END, PROFILES, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, cost_usd, priced_models,
                         resolve, user)
from . import arm_tags
from .rules import Candidate

# What the prompt asks for in place of a name the passage does not give.
UNNAMED = "unnamed"
SYSTEM = """You read one passage from a company's SEC filing and record the business relationships it states between the
filing company (the issuer) and other companies. Use only the passage. Never use what you know about these companies from
elsewhere, and never add a company or relationship the passage does not state.

For each relationship give:
- counterparty: the other company's name exactly as the passage writes it, or "unnamed" if the passage gives no name
- role: what the counterparty is to the issuer: customer (buys from the issuer), supplier (sells to the issuer), subsidiary,
  parent, competitor or partner
- status: current, past (only an earlier period is described), terminated, proposed, negated (the passage says there is no
  such relationship) or unclear
- exposure: the weight the passage gives, such as "12% revenue" or "35% receivables", "major" for qualitative importance,
  "named" for a name with no weight, or "" if nothing is said
- quote: the shortest exact words from the passage that support it, copied character for character

Record nothing if the passage states no relationship. Call record_relationships once."""
TOOL = {
    "name": "record_relationships",
    "description": "Record every relationship the passage states, or an empty list.",
    "input_schema": {"type": "object", "required": ["relationships"], "properties": {"relationships": {"type": "array", "items": {
        "type": "object", "required": ["counterparty", "role", "status", "exposure", "quote"],
        "properties": {"counterparty": {"type": "string"}, "role": {"type": "string", "enum": sorted(ROLES)},
                       "status": {"type": "string", "enum": sorted(STATUSES)}, "exposure": {"type": "string"},
                       "quote": {"type": "string"}}}}}},
}
# The prompt and the tool name the version, so an edit to either can never reuse answers given to the old wording.
PROMPT_VERSION = prompt_version("relations", SYSTEM, TOOL)
MAX_OUTPUT = 1200
# For the dry run: output tokens per passage, a guess until a run measures it, and characters per token.
OUTPUT_GUESS = 150
CHARS_PER_TOKEN = 4
CACHE = ROOT / "llm_cache"
PREDICTIONS = ROOT / "labels" / "runs"


def run_path(sheet: Path, arm: str) -> Path:
    """Where a run's predictions go: one folder per sheet, so runs on different sheets never overwrite each other."""
    folder = PREDICTIONS / sheet.stem
    folder.mkdir(parents=True, exist_ok=True)
    return folder / (re.sub(r"[^A-Za-z0-9._-]", "_", arm) + ".json")


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


def prompt_text(row: dict[str, str]) -> str:
    return f"Issuer: {row['issuer']}\nSection: {row['section']} {row['heading']}\n\nPassage:\n{row['text']}"


def fixed_tokens() -> int:
    """The system prompt and tool definition, sent with every passage."""
    return estimate_tokens(SYSTEM) + estimate_tokens(json.dumps(TOOL))


def dry_run(rows: list[dict[str, str]], models: tuple[str, ...] | None = None) -> dict[str, Any]:
    # One request per passage, each costed alone: a model with a long-prompt rate bills by each request's length.
    requests = [Tokens(input=fixed_tokens() + estimate_tokens(prompt_text(r)), output=OUTPUT_GUESS) for r in rows if r["frame"] != "ex21"]
    return {"passages": len(requests), "input_tokens": sum(t.input for t in requests), "output_tokens": sum(t.output for t in requests),
            "cost_usd": {m: round(sum(cost_usd(PROFILES[m], t) or 0.0 for t in requests), 4) for m in models or priced_models()}}


def cache_key(model: str, row: dict[str, str]) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}\0{model}\0{prompt_text(row)}".encode()).hexdigest()


def checked(relationships: Any, passage: str) -> tuple[list[Candidate], int]:
    """The well-formed relationships whose quote is in the passage, and how many were dropped."""
    kept, dropped = [], 0
    for r in relationships if isinstance(relationships, list) else []:
        try:
            candidate = Candidate(str(r["counterparty"]), r["role"], r["status"], str(r["exposure"]), str(r["quote"]))
        except (KeyError, TypeError):
            dropped += 1
            continue
        if candidate.role in ROLES and candidate.status in STATUSES and squeeze(candidate.quote) and squeeze(candidate.quote) in squeeze(passage):
            kept.append(candidate)
        else:
            dropped += 1
    return kept, dropped


def client_for(spec: str) -> tuple[ModelClient, str, Profile | None]:
    from ..llm.providers.openai_compatible import DIALECTS, OpenAICompatible
    provider, model, profile = resolve(spec)
    if provider not in DIALECTS:
        raise SystemExit(f"{spec}: no adapter for {provider} here. Name an OpenAI-compatible endpoint, such as openrouter:<model>.")
    return OpenAICompatible(provider), model, profile


def run(rows: list[dict[str, str]], client: ModelClient, model: str, price: Profile, budget: float,
        cache: Path = CACHE) -> dict[str, Any]:
    """`price` costs each request for the budget: the model's own profile, or a stand-in such as claude-haiku-5-5 for a model
    reached through a router. A charge the provider reports itself is used instead where it gives one (cost_usd)."""
    if not price.priced:
        raise SystemExit(f"{model}: no prices known, so --budget cannot be enforced. Pass --price-as with a profile in llm/model.py.")
    cache.mkdir(parents=True, exist_ok=True)
    predictions: dict[str, list[dict[str, str]]] = {}
    spent, dropped, requests, failed = 0.0, 0, 0, 0
    for row in (r for r in rows if r["frame"] != "ex21"):
        path = cache / f"{cache_key(model, row)}.json"
        if path.exists():
            answer = json.loads(path.read_text(encoding="utf-8"))
        else:
            estimate = Tokens(input=fixed_tokens() + estimate_tokens(prompt_text(row)), output=MAX_OUTPUT)
            if spent + (cost_usd(price, estimate) or 0.0) > budget:
                print(f"Stopped before {row['row_id']}: the next request could pass the budget of ${budget:.2f}.")
                break
            turn = client.turn(TurnRequest(model=model, system=SYSTEM, tools=[TOOL], history=[user(prompt_text(row))],
                                           max_output_tokens=MAX_OUTPUT), Callbacks())
            call = next((c for c in turn.tool_calls if c.name == TOOL["name"]), None)
            spent += cost_usd(price, turn.tokens) or 0.0
            requests += 1
            # The adapter does not force the tool, so a reply without the call is a failure, not "no relationships". A
            # failure is not cached, so a later run asks again.
            # The adapter reports a reply with a tool call as stopping for TOOL_CALLS; a reply cut off (LENGTH) is a failure.
            if call is None or call.input is None or turn.stop not in (END, TOOL_CALLS):
                failed += 1
                predictions[row["row_id"]] = []
                continue
            answer = {"prompt_version": PROMPT_VERSION, "model": model, "relationships": call.input.get("relationships"),
                      "tokens": vars(turn.tokens), "cost_usd": cost_usd(price, turn.tokens), "stop": turn.stop}
            path.write_text(json.dumps(answer, indent=1) + "\n", encoding="utf-8")
        kept, lost = checked(answer["relationships"], row["text"])
        dropped += lost
        predictions[row["row_id"]] = [vars(c) for c in kept]
    return {"predictions": predictions, "requests": requests, "spent_usd": round(spent, 4), "dropped_quotes": dropped,
            "failed": failed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.dry_run:
        print(json.dumps(dry_run(rows), indent=1))
        return 0
    client, model, profile = client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = run(rows, client, model, price, args.budget)
    out = run_path(args.sheet, f"llm_{PROMPT_VERSION}_{model}_{arm_tags.tag('llm')}")
    out.write_text(json.dumps(result["predictions"], indent=1) + "\n", encoding="utf-8")
    print(f"{result['requests']} request(s), ${result['spent_usd']}, {result['dropped_quotes']} unsupported quote(s) dropped, {result['failed']} failed reply(ies), not cached. "
          f"Predictions: {out}\nScore them with: python3 -m linkgraph.annotation.score_relations --predictions {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
