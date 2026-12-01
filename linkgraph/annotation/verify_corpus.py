"""The semantic check on a whole links file: the verifier of extract/verify.py reads every passage link's own passage.

    python -m linkgraph.annotation.verify_corpus --links semis_all_links.json --dry-run
    python -m linkgraph.annotation.verify_corpus --links semis_all_links.json --model SPEC --budget USD [--price-as PROFILE]

The passages are the ones corpus_links saved beside the links, so the verifier reads exactly what was extracted from; a links file
written before passages were saved is refused. Only links the loader would store are asked about. XBRL and Exhibit 21 links
have no passage and are not asked about. Verdicts are cached per passage by verify.py, so a run stopped by its budget is
finished by running it again, at no cost for what was answered.

The verdicts go to `<links stem>.verdicts.<model>.<prompt version>.json` beside the links file, keyed by slot and the link's position in
its slot, with the SHA-256 of the links file they belong to. The loader stores them as semantic check outcomes
(`load.py --verdicts`) and refuses a file of other links or a run the budget stopped before every link was asked about; a
claim the model gave no valid verdict for loads as not_checked."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping

from ..extract import arm_tags, llm_arm, verify
from ..llm.model import PROFILES
from ..store.load import KIND
from .corpus_links import passage_key

ROOT = Path(__file__).resolve().parent
# The model's links, and the rules' text and table links of a links file written before the model replaced them.
CHECKED_SOURCES = ("llm", "text", "table")

Work = tuple[list[dict[str, str]], dict[str, list[dict[str, str]]], dict[str, list[tuple[str, int]]]]


def work(slots: Mapping[str, Mapping[str, Any]]) -> Work:
    """The verifier's rows, one per cited passage, its claims in link order, and for each row the (slot, ordinal) of each
    claim, so every verdict goes back to its link.

    Raises:
        SystemExit: a slot has text or table links but no saved passages, or a link cites a passage that is not saved."""
    rows: list[dict[str, str]] = []
    claims: dict[str, list[dict[str, str]]] = {}
    owners: dict[str, list[tuple[str, int]]] = {}
    for slot in sorted(slots):
        entry = slots[slot]
        passages = entry.get("passages")
        for ordinal, link in enumerate(entry["links"]):
            # A status the loader does not store is skipped there, so it is not asked about here.
            if link["source"] not in CHECKED_SOURCES or link["status"] not in KIND:
                continue
            if passages is None:
                raise SystemExit(f"{slot}: the links file saved no passages; extract it again with corpus_links")
            key = passage_key(link["source"], link["narrative_id"])
            if key not in passages:
                raise SystemExit(f"{slot}: link {ordinal} cites passage {key}, which the links file does not hold")
            row_id = f"{slot}|{key}"
            if row_id not in claims:
                passage = passages[key]
                rows.append({"row_id": row_id, "frame": link["source"], "slot": slot, "issuer": link["issuer"],
                             "section": passage["section"], "heading": passage["heading"], "text": passage["text"]})
                claims[row_id], owners[row_id] = [], []
            claims[row_id].append({field: str(link.get(field) or "") for field in verify.FIELDS})
            owners[row_id].append((slot, ordinal))
    return rows, claims, owners


def verdicts_by_link(audit: Mapping[str, list[dict[str, str]]],
                     owners: Mapping[str, list[tuple[str, int]]]) -> dict[str, dict[str, dict[str, str]]]:
    """Each checked link's verdict, its corrections, flow, kind and reason, by slot and then ordinal (a string, as JSON keys
    are)."""
    out: dict[str, dict[str, dict[str, str]]] = {}
    for row_id, judged in audit.items():
        for (slot, ordinal), claim in zip(owners[row_id], judged):
            out.setdefault(slot, {})[str(ordinal)] = verify.outcome(claim["verdict"], next(
                (claim[field] for name, (_, field, _) in verify.CORRECTIONS.items() if claim["verdict"] == name), ""),
                claim["reason"], claim.get("flow", ""), claim.get("kind", ""))
    return out


def verdicts_path(links: Path, model: str) -> Path:
    """Named by model and prompt version, so a run under a new prompt never overwrites an earlier one."""
    return links.with_name(f"{links.stem}.verdicts.{re.sub(r'[^A-Za-z0-9._-]', '_', model)}.{verify.PROMPT_VERSION}.json")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--links", required=True, help="links file under --root, written by corpus_links")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    parser.add_argument("--budget", type=float, default=0.0, help="most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="a model in llm/model.py whose prices cost the requests, for a model reached by a router")
    parser.add_argument("--batch-size", type=int, default=verify.BATCH_SIZE, help="passages per request")
    args = parser.parse_args(argv)
    path = args.root / args.links
    raw = path.read_bytes()
    rows, claims, owners = work(json.loads(raw))
    if args.dry_run:
        estimate = verify.dry_run(rows, claims, args.batch_size)
        longest = max(rows, key=lambda row: len(row["text"]), default=None)
        crowded = max(claims, key=lambda key: len(claims[key]), default=None)
        estimate["longest_passage"] = {"row_id": longest["row_id"], "characters": len(longest["text"])} if longest else None
        estimate["most_claims"] = {"row_id": crowded, "claims": len(claims[crowded])} if crowded else None
        print(json.dumps(estimate, indent=1))
        return 0
    client, model, profile = llm_arm.client_for(args.model)
    price = PROFILES[args.price_as] if args.price_as else profile
    if price is None:
        raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    result = verify.verify(rows, claims, client, model, price, args.budget, llm_arm.CACHE, args.batch_size)
    complete = not result["unverified"]
    by_link = verdicts_by_link(result["verdicts"], owners)
    counts = Counter(v["verdict"] for links in by_link.values() for v in links.values())
    out = verdicts_path(path, model)
    out.write_text(json.dumps({"prompt_version": verify.PROMPT_VERSION, "model": model, "code_tag": arm_tags.tag("verify_corpus"),
                               "links": path.name, "links_sha256": hashlib.sha256(raw).hexdigest(), "complete": complete,
                               "failed": result["failed"], "unverified": result["unverified"],
                               "counts": dict(sorted(counts.items())), "verdicts": by_link}, indent=1, ensure_ascii=False) + "\n",
                   encoding="utf-8")
    print(f"{result['claims']} claim(s), {result['requests']} request(s), ${result['spent_usd']}. Verdicts: {json.dumps(dict(counts))}")
    if not complete:
        print(f"Partial: {result['unverified']} claim(s) were not asked, so the loader refuses this file. Run again to ask "
              "about them, at no cost for the verdicts already cached.")
    if result["failed"]:
        print(f"Partial: {result['failed']} claim(s) got no valid verdict; they load as not_checked. Run again to ask again.")
    print(f"Verdicts: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
