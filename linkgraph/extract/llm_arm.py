"""LLM arm of the extraction benchmark: a sheet's passages, read by a model through one frozen prompt.

    python3 -m linkgraph.extract.llm_arm --dry-run [SHEET]                       # token estimate; no requests
    python3 -m linkgraph.extract.llm_arm --model SPEC [SHEET]                    # run, cache, and save predictions

SPEC names an OpenAI-compatible endpoint, `openrouter:<model id>` or `ollama:<model>`; the key comes from that provider's
environment variable. Each answer is cached by prompt version, model and passage, so a rerun asks nothing again
and the frozen run can be repeated. A relationship whose quote is not in the passage is dropped and counted: the
model may not add what the passage does not say."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from ..annotation.check_relations import DEFAULT_SHEET, ROLES, ROOT, STATUSES, read_sheet
from ..annotation.check_truth import squeeze
from ..llm.judge import prompt_version
from ..llm.model import END, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, resolve, user
from . import arm_tags
from .candidate import Candidate

# What the prompt asks for in place of a name the passage does not give.
UNNAMED = "unnamed"
SYSTEM = """You read one passage from a company's SEC filing and record the business relationships it states between the
filing company (the issuer) and other companies. Use only the passage. Never use what you know about these companies from
elsewhere, and never add a company or relationship the passage does not state.

A relationship has two parties: the issuer itself and another company. The issuer's directors, officers and employees are
not the issuer, so a person's career, past jobs or board seats at another company state no relationship with that company.
Nor does a company named only in the history of the issuer or of its people, unless the passage says how the issuer itself
was tied to it, such as a former parent.

For each relationship give:
- counterparty: the other company's name exactly as the passage writes it, or "unnamed" if the passage gives no name
- role: what the counterparty is to the issuer: customer (buys from the issuer), supplier (sells to the issuer), subsidiary,
  parent, competitor or partner
- status: current, past (the issuer itself had it, but only in an earlier period), terminated, proposed, negated (the
  passage says there is no such relationship) or unclear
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
# Requests in flight at once. Each waits mostly on the model, so threads are enough; a busy endpoint is asked again by the
# client, one request at a time.
JOBS = 4
T, R = TypeVar("T"), TypeVar("R")


def asked(prompts: list[T], ask: Callable[[T], R], jobs: int = JOBS) -> Iterator[tuple[T, R]]:
    """Each prompt with its answer, `jobs` requests at a time, in the order the answers come back. A request that raises
    stops the run: requests not yet sent are cancelled, and the error is raised once those in flight have ended."""
    if jobs < 1:
        raise ValueError(f"jobs must be at least 1, not {jobs}")
    pool = ThreadPoolExecutor(max_workers=jobs)
    try:
        pending = {pool.submit(ask, prompt): prompt for prompt in prompts}
        for done in as_completed(pending):
            yield pending[done], done.result()
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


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


def dry_run(rows: list[dict[str, str]]) -> dict[str, Any]:
    # One request per passage.
    requests = [Tokens(input=fixed_tokens() + estimate_tokens(prompt_text(r)), output=OUTPUT_GUESS) for r in rows if r["frame"] != "ex21"]
    return {"passages": len(requests), "input_tokens": sum(t.input for t in requests), "output_tokens": sum(t.output for t in requests)}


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
    from ..llm.providers.claude import PROVIDER as ANTHROPIC, Claude
    from ..llm.providers.openai_compatible import OpenAICompatible
    provider, model, profile = resolve(spec)
    if provider == ANTHROPIC:
        # Claude ids hold no colon, so a colon left after `anthropic:` is taken off means a prefix nobody serves: a typo.
        if ":" in model:
            raise SystemExit(f"{spec}: no provider here serves this. Name a Claude model, such as anthropic:claude-sonnet-5-5, "
                             "or an OpenAI-compatible endpoint, such as openrouter:<model>.")
        return Claude(), model, profile
    return OpenAICompatible(provider, window=profile.window if profile else None), model, profile


def run(rows: list[dict[str, str]], client: ModelClient, model: str, cache: Path = CACHE) -> dict[str, Any]:
    cache.mkdir(parents=True, exist_ok=True)
    predictions: dict[str, list[dict[str, str]]] = {}
    dropped, requests, failed = 0, 0, 0
    for row in (r for r in rows if r["frame"] != "ex21"):
        path = cache / f"{cache_key(model, row)}.json"
        if path.exists():
            answer = json.loads(path.read_text(encoding="utf-8"))
        else:
            turn = client.turn(TurnRequest(model=model, system=SYSTEM, tools=[TOOL], history=[user(prompt_text(row))],
                                           max_output_tokens=MAX_OUTPUT), Callbacks())
            call = next((c for c in turn.tool_calls if c.name == TOOL["name"]), None)
            requests += 1
            # The adapter does not force the tool, so a reply without the call is a failure, not "no relationships". A
            # failure is not cached, so a later run asks again.
            # A reply with a tool call stops for TOOL_CALLS even when it was cut off, so the finish reason is checked too.
            if call is None or call.input is None or turn.stop not in (END, TOOL_CALLS) or turn.notes.get("finish_reason") == "length":
                failed += 1
                predictions[row["row_id"]] = []
                continue
            answer = {"prompt_version": PROMPT_VERSION, "model": model, "relationships": call.input.get("relationships"),
                      "tokens": vars(turn.tokens), "stop": turn.stop}
            path.write_text(json.dumps(answer, indent=1) + "\n", encoding="utf-8")
        kept, lost = checked(answer["relationships"], row["text"])
        dropped += lost
        predictions[row["row_id"]] = [vars(c) for c in kept]
    return {"predictions": predictions, "requests": requests, "dropped_quotes": dropped,
            "failed": failed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    if args.dry_run:
        print(json.dumps(dry_run(rows), indent=1))
        return 0
    client, model, _ = client_for(args.model)
    result = run(rows, client, model)
    out = run_path(args.sheet, f"llm_{PROMPT_VERSION}_{model}_{arm_tags.tag('llm')}")
    out.write_text(json.dumps(result["predictions"], indent=1) + "\n", encoding="utf-8")
    print(f"{result['requests']} request(s), {result['dropped_quotes']} unsupported quote(s) dropped, {result['failed']} failed reply(ies), not cached. "
          f"Predictions: {out}\nScore them with: python3 -m linkgraph.annotation.score_relations --predictions {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
