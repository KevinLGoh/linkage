"""Production extraction: a model reads every passage of a 10-K's business, risk, MD&A and financial-statement items, with
no word list choosing what it reads.

    python3 -m linkgraph.extract.model_arm --dry-run [--manifest NAME ...]
    python3 -m linkgraph.extract.model_arm --model SPEC [--price-as PROFILE] --budget USD [--manifest NAME ...]

Each mode covers semis_manifest.json and semis_all_manifest.json, or the manifests named with --manifest (repeatable).
The passages are routed by the section the parser placed them in (`ROUTED_ITEMS`); a table is read as its rows. A filing
none of whose passages lies in those items (its sections could not be placed) is read whole. Passages are sent several to a
request under hybrid.py's batched prompt, and each passage's answer is cached on its own under llm_cache/model_arm/, keyed
by the prompt version, the model and the passage as the model reads it, so a change to one passage, or to how passages are
batched, never loses the answers to the others. A reply cut off, without the tool call, or with a relationship given to no passage of the request caches nothing, and the passages
are asked again next run. The run stops before a request that could pass --budget, and records the model it asked.

corpus_links reads only this cache: a passage no model has answered gives no links and is counted as awaiting. A
relationship whose quote is not in its passage is dropped there (llm_arm.checked)."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..llm.model import END, PROFILES, TOOL_CALLS, Callbacks, ModelClient, Profile, Tokens, TurnRequest, cost_usd, priced_models, user
from ..structured.table_view import row_text
from . import hybrid, llm_arm
from .rules import Candidate

# Form 10-K's items that state a business's relationships: Item 1 (business), 1A (risk factors), 7 (management's
# discussion and analysis) and 8 (financial statements and their notes), as the parser keys them.
ROUTED_ITEMS = frozenset({"item_1", "item_1a", "item_7", "item_8"})
SECTIONS, WHOLE_FILING = "sections", "whole_filing"
SYSTEM, TOOL, PROMPT_VERSION = hybrid.SYSTEM, hybrid.TOOL, hybrid.PROMPT_VERSION
# One request reads at most about this many passage tokens; a longer passage goes alone.
BATCH_TOKENS = 8000
MAX_OUTPUT = hybrid.BATCH_MAX_OUTPUT
# For the dry run: output tokens per request, a guess until a run measures it. Most routed passages state no relationship.
OUTPUT_PER_REQUEST = 300
ROW_SEPARATOR = " || "
CACHE = Path("llm_cache") / "model_arm"
MODEL_RECORD = "model.json"
SOURCE = "llm"


@dataclass(frozen=True)
class Passage:
    narrative_id: str
    read_as: str              # text, or table for a table read as its rows
    section: str
    heading: str
    text: str                 # exactly what the model reads, and what its quotes are checked against
    rows: tuple[str, ...]     # a table's rows, each as displayed, for the source check; empty for text

    def row(self, issuer: str) -> dict[str, str]:
        return {"row_id": self.narrative_id, "issuer": issuer, "section": self.section, "heading": self.heading, "text": self.text}


def table_rows(read: Any, block: Any) -> tuple[str, ...]:
    view = read.view_at(block.start, block.end)
    if view is None:
        return ()
    labels = row_text(view.column_labels)
    return tuple(line for line in (*view.header_lines, labels, *(row_text(r) for r in view.rows)) if line.strip())


def passages(narrative: Any, read: Any) -> list[Passage]:
    """Every passage of the filing with something to read: its text, or a table's rows. Headings are read like any text."""
    out = []
    for block in narrative.blocks:
        heading = " > ".join(block.heading_path)
        if block.kind == "table" and not block.text:
            rows = table_rows(read, block)
            if rows:
                out.append(Passage(block.narrative_id, "table", block.section_key or "", heading, ROW_SEPARATOR.join(rows), rows))
        elif block.text.strip():
            out.append(Passage(block.narrative_id, "text", block.section_key or "", heading, " ".join(block.text.split()), ()))
    return out


def routed(found: list[Passage]) -> tuple[list[Passage], str]:
    """The passages in `ROUTED_ITEMS`, or every passage where none is, with which of the two it is."""
    inside = [p for p in found if p.section in ROUTED_ITEMS]
    return (inside, SECTIONS) if inside else (found, WHOLE_FILING)


def cache_key(model: str, row: Mapping[str, str]) -> str:
    return hashlib.sha256(f"{PROMPT_VERSION}\0{model}\0{llm_arm.prompt_text(dict(row))}".encode()).hexdigest()


def batches(rows: list[dict[str, str]], limit: int = BATCH_TOKENS) -> list[list[dict[str, str]]]:
    """Rows in order, as many to a request as fit in `limit` passage tokens."""
    out: list[list[dict[str, str]]] = []
    size = 0
    for row in rows:
        tokens = llm_arm.estimate_tokens(llm_arm.prompt_text(row))
        if out and size + tokens <= limit:
            out[-1].append(row)
            size += tokens
        else:
            out.append([row])
            size = tokens
    return out


def fixed_tokens() -> int:
    return hybrid.fixed_tokens()


def request_tokens(batch: list[dict[str, str]], output: int = OUTPUT_PER_REQUEST) -> Tokens:
    return Tokens(input=fixed_tokens() + llm_arm.estimate_tokens(hybrid.batch_text(batch)), output=output)


def cache_folder(root: Path) -> Path:
    return root / CACHE


def extracting_model(root: Path) -> str | None:
    """The model whose answers corpus_links reads: the one the paid run last asked."""
    record = cache_folder(root) / MODEL_RECORD
    return json.loads(record.read_text(encoding="utf-8"))["model"] if record.exists() else None


def cached(cache: Path, model: str, row: Mapping[str, str]) -> list[Any] | None:
    """The relationships the model gave for this passage, unchecked, or None where it has given none yet."""
    path = cache / f"{cache_key(model, row)}.json"
    return json.loads(path.read_text(encoding="utf-8"))["relationships"] if path.exists() else None


def answer(cache: Path, model: str | None, row: Mapping[str, str]) -> tuple[list[Candidate], int] | None:
    """The passage's relationships whose quotes it contains, and how many were dropped; None while it awaits extraction."""
    found = cached(cache, model, row) if model else None
    return None if found is None else llm_arm.checked(found, row["text"])


def unanswered(rows: Iterable[dict[str, str]], cache: Path, model: str | None) -> list[dict[str, str]]:
    """Distinct passages, as the model reads them, with no cached answer: a passage repeated across filings is asked once."""
    distinct = {llm_arm.prompt_text(r): r for r in rows}
    return [r for r in distinct.values() if model is None or not (cache / f"{cache_key(model, r)}.json").exists()]


def dry_run(rows: list[dict[str, str]], limit: int = BATCH_TOKENS, models: tuple[str, ...] | None = None) -> dict[str, Any]:
    # Each request costed alone: a model with a long-prompt rate bills by each request's own length.
    requests = [request_tokens(b) for b in batches(rows, limit)]
    return {"passages": len(rows), "requests": len(requests), "input_tokens": sum(t.input for t in requests),
            "output_tokens": sum(t.output for t in requests),
            "cost_usd": {m: round(sum(cost_usd(PROFILES[m], t) or 0.0 for t in requests), 4) for m in models or priced_models()}}


def passage_number(relationship: Any) -> int | None:
    number = relationship.get("passage") if isinstance(relationship, dict) else None
    if isinstance(number, str) and number.strip().isdigit():
        return int(number)
    return number if isinstance(number, int) and not isinstance(number, bool) else None


def extract(rows: list[dict[str, str]], client: ModelClient, model: str, price: Profile, budget: float, cache: Path,
            limit: int = BATCH_TOKENS) -> dict[str, Any]:
    """Ask about every row not yet answered in the cache, and cache each passage's answer on its own.

    Raises:
        SystemExit: `price` has no prices, so the budget cannot be enforced.
    """
    if not price.priced:
        raise SystemExit(f"{model}: no prices known, so --budget cannot be enforced. Pass --price-as with a profile in llm/model.py.")
    cache.mkdir(parents=True, exist_ok=True)
    (cache / MODEL_RECORD).write_text(json.dumps({"model": model, "prompt_version": PROMPT_VERSION}) + "\n", encoding="utf-8")
    to_ask = unanswered(rows, cache, model)
    spent, requests, failed, unasked = 0.0, 0, 0, 0
    for batch in batches(to_ask, limit):
        estimate = request_tokens(batch, MAX_OUTPUT)
        if unasked or spent + (cost_usd(price, estimate) or 0.0) > budget:
            unasked += len(batch)
            continue
        text = hybrid.batch_text(batch)
        turn = client.turn(TurnRequest(model=model, system=SYSTEM, tools=[TOOL], history=[user(text)], max_output_tokens=MAX_OUTPUT),
                           Callbacks())
        spent += cost_usd(price, turn.tokens) or 0.0
        requests += 1
        call = next((c for c in turn.tool_calls if c.name == TOOL["name"]), None)
        # A reply with the call stops with TOOL_CALLS; one cut off at the output limit is a failure even if it parsed.
        if call is None or call.input is None or turn.stop not in (END, TOOL_CALLS) or turn.notes.get("finish_reason") == "length":
            failed += len(batch)
            continue
        found = call.input.get("relationships")
        found = found if isinstance(found, list) else []
        # A relationship given to no passage of the batch would leave a passage cached without it for good.
        if any(passage_number(r) not in range(1, len(batch) + 1) for r in found):
            failed += len(batch)
            continue
        request = hashlib.sha256(text.encode()).hexdigest()
        for number, row in enumerate(batch, 1):
            mine = [r for r in found if passage_number(r) == number]
            entry = {"prompt_version": PROMPT_VERSION, "model": model, "relationships": mine, "request_sha256": request,
                     "request_passages": len(batch), "request_tokens": vars(turn.tokens)}
            (cache / f"{cache_key(model, row)}.json").write_text(json.dumps(entry, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"passages": len(to_ask), "requests": requests, "spent_usd": round(spent, 4), "failed": failed, "unasked": unasked}


def filing_rows(root: Path, entry: Mapping[str, Any]) -> tuple[list[Passage], list[Passage], str]:
    """Every passage of the filing's primary document, the routed ones, and how they were routed."""
    from .. import pipeline
    primary = entry["documents"][0]
    read = pipeline.read_document((root / primary["path"]).read_bytes(), primary["name"], "10-K")
    found = passages(pipeline.read_filing([read], "10-K").narrative, read)
    chosen, routing = routed(found)
    return found, chosen, routing


def corpus_rows(root: Path, manifest_names: list[str]) -> tuple[list[dict[str, str]], int, int]:
    """The routed rows of every filing in the manifests, each filing once, with the number of filings and how many of them
    were read whole."""
    from ..annotation.fetch_semis import _load_manifest
    rows: list[dict[str, str]] = []
    seen: set[str] = set()
    whole = 0
    for manifest_name in manifest_names:
        for _, entry in sorted(_load_manifest(root, manifest_name)["slots"].items()):
            if entry.get("status") != "ok" or entry["accession"] in seen:
                continue
            seen.add(entry["accession"])
            _, chosen, routing = filing_rows(root, entry)
            whole += routing == WHOLE_FILING
            rows += [p.row(entry["company"]) for p in chosen]
    return rows, len(seen), whole


def main(argv: list[str] | None = None) -> int:
    from ..annotation.fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="tokens and cost of the passages not yet answered; no requests")
    mode.add_argument("--model", help="the model to ask, such as openrouter:<model>")
    parser.add_argument("--manifest", action="append", help=f"a manifest under --root, repeatable (default: {MANIFEST_NAME} and {ALL_MANIFEST_NAME})")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent / "annotation")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    parser.add_argument("--batch-tokens", type=int, default=BATCH_TOKENS, help="passage tokens per request (default: %(default)s)")
    args = parser.parse_args(argv)
    rows, filings, whole = corpus_rows(args.root, args.manifest or [MANIFEST_NAME, ALL_MANIFEST_NAME])
    cache = cache_folder(args.root)
    if args.dry_run:
        model = extracting_model(args.root)
        estimate = dry_run(unanswered(rows, cache, model), args.batch_tokens)
        print(json.dumps({"filings": filings, "read_whole": whole, "routed_passages": len(rows), "answered_by": model,
                          "to_ask": estimate}, indent=1))
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = extract(rows, client, model, price, args.budget, cache, args.batch_tokens)
    print(f"{filings} filing(s), {len(rows)} routed passage(s), {result['passages']} to ask: {result['requests']} request(s), "
          f"${result['spent_usd']}; {result['failed']} passage(s) without a usable reply, {result['unasked']} left for the budget. "
          "Run corpus_links again to read the answers.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
