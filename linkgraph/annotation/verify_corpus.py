"""The semantic check on a whole links file: the verifier of extract/verify.py reads every passage link's own passage.

    python -m linkgraph.annotation.verify_corpus --links semis_all_links.json --dry-run
    python -m linkgraph.annotation.verify_corpus --links semis_all_links.json --model SPEC [--jobs N]
    python -m linkgraph.annotation.verify_corpus --links semis_all_links.json --model SPEC --retry-failed

The passages are the ones corpus_links saved beside the links, so the verifier reads exactly what was extracted from; a links file
written before passages were saved is refused. Only links the loader would store are asked about. XBRL and Exhibit 21 links
have no passage and are not asked about. Verdicts are cached per passage by verify.py, so an interrupted run is
finished by running it again, without asking about what was answered.

The verdicts go to `<links stem>.verdicts.<model>.<prompt version>.json` beside the links file, keyed by slot and the link's position in
its slot, with the SHA-256 of the links file they belong to. The loader stores them as semantic check outcomes
(`load.py --verdicts`) and refuses a file of other links or an incomplete run; a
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

from ..core.files import write_atomically
from ..extract import arm_tags, llm_arm, verify
from ..llm.model import ModelClient
from ..store.load import KIND, read_verdicts
from .corpus_links import passage_key
from .fetch_semis import exclusive

ROOT = Path(__file__).resolve().parent
# The model's links, and the rules' text and table links of a links file written before the model replaced them.
CHECKED_SOURCES = ("llm", "text", "table")

Work = tuple[list[dict[str, str]], dict[str, list[dict[str, str]]], dict[str, list[tuple[str, int]]]]


def work(slots: Mapping[str, Mapping[str, Any]], *, graph_eligible_only: bool = False) -> Work:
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
            # load.py creates neither a named node nor an unnamed exposure record for these claims.
            if (graph_eligible_only and link["counterparty"].strip().lower() == llm_arm.UNNAMED
                    and not any(c.isdigit() for c in link.get("exposure") or "")):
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


def unanswered(original: Work, by_link: Mapping[str, Mapping[str, Mapping[str, str]]]) -> Work:
    rows, claims, owners = original
    pending_rows, pending_claims, pending_owners = [], {}, {}
    for row in rows:
        row_id = row["row_id"]
        missing = [(claim, (slot, ordinal)) for claim, (slot, ordinal) in zip(claims[row_id], owners[row_id])
                   if by_link.get(slot, {}).get(str(ordinal), {}).get("verdict") not in verify.VERDICTS]
        if missing:
            pending_rows.append(row)
            pending_claims[row_id] = [claim for claim, _ in missing]
            pending_owners[row_id] = [reference for _, reference in missing]
    return pending_rows, pending_claims, pending_owners


def retry_failed(out: Path, digest: str, original: Work, client: ModelClient, model: str,
                 cache: Path, size: int, jobs: int) -> int:
    """Retry unresolved claims and checkpoint each recovered verdict before publishing the merged result."""
    saved = read_verdicts(out, digest)
    identity = {"links_sha256": digest, "model": model, "prompt_version": verify.PROMPT_VERSION}
    if any(saved.get(field) != value for field, value in identity.items()):
        raise SystemExit(f"{out.name} uses a different verifier model or prompt.")
    by_link = saved["verdicts"]
    journal_path = out.with_suffix(".retry.jsonl")
    if not journal_path.exists():
        if not unanswered(original, by_link)[0]:
            print(f"All claims already have verdicts in {out.name}.")
            return 0
        write_atomically(journal_path, (json.dumps(identity) + "\n").encode())

    def merge(updates: list) -> None:
        for slot, ordinal, verdict in updates:
            links = by_link.setdefault(slot, {})
            if links.get(str(ordinal), {}).get("verdict") not in verify.VERDICTS:
                links[str(ordinal)] = verdict

    with journal_path.open("a+", encoding="utf-8") as journal:
        journal.seek(0)
        line = journal.readline()
        if json.loads(line) != identity:
            raise SystemExit(f"{journal_path.name} belongs to a different verification run.")
        for line in journal:
            try:
                updates = json.loads(line)
            except json.JSONDecodeError:
                continue
            merge(updates)
        if not line.endswith("\n"):
            journal.write("\n")

        def record(references: list[tuple[str, int]], answers: list[dict[str, str] | None]) -> None:
            updates = [(slot, ordinal, verdict) for (slot, ordinal), verdict in zip(references, answers)
                       if verdict and verdict["verdict"] in verify.VERDICTS
                       and by_link.get(slot, {}).get(str(ordinal), {}).get("verdict") not in verify.VERDICTS]
            if updates:
                journal.write(json.dumps(updates) + "\n")
                journal.flush()
                merge(updates)

        # An identical passage elsewhere may already have put a verdict for the full claim set in the cache.
        _, original_claims, original_owners = original
        for row in unanswered(original, by_link)[0]:
            row_id = row["row_id"]
            cache_path = cache / f"{verify.cache_key(model, row, original_claims[row_id])}.json"
            if cache_path.is_file():
                record(original_owners[row_id], json.loads(cache_path.read_text(encoding="utf-8"))["verdicts"])

        for attempt, batch_size in enumerate((size, min(size, 4), 1), 1):
            rows, claims, owners = unanswered(original, by_link)
            if not rows:
                break
            print(f"Retry pass {attempt}. Checking {sum(map(len, claims.values())):,} unresolved claims.", flush=True)
            verify.verify(rows, claims, client, model, cache, batch_size, jobs, retry_transport=True,
                          on_verdicts=lambda row_id, answers: record(owners[row_id], answers))

    for references in unanswered(original, by_link)[2].values():
        for slot, ordinal in references:
            by_link.setdefault(slot, {})[str(ordinal)] = verify.outcome("failed")
    counts = Counter(v["verdict"] for links in by_link.values() for v in links.values())
    saved.pop("sha256")
    saved.update(failed=counts["failed"], counts=dict(sorted(counts.items())))
    write_atomically(out, (json.dumps(saved, indent=1, ensure_ascii=False) + "\n").encode())
    journal_path.unlink()
    print(f"{counts['failed']:,} claims remain unresolved. Verdicts: {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--links", required=True, help="links file under --root, written by corpus_links")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--model")
    parser.add_argument("--batch-size", type=int, default=verify.BATCH_SIZE, help="passages per request")
    parser.add_argument("--jobs", type=int, default=llm_arm.JOBS, help="requests in flight at once (default: %(default)s)")
    parser.add_argument("--retry-failed", action="store_true", help="resume saved verdicts and retry only unresolved claims")
    parser.add_argument("--graph-eligible-only", action="store_true",
                        help="skip unnamed claims with no numeric exposure, which the graph loader never stores")
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.retry_failed and args.dry_run:
        parser.error("--retry-failed requires --model")
    path = args.root / args.links
    raw = path.read_bytes()
    slots = json.loads(raw)
    if args.dry_run:
        rows, claims, owners = work(slots, graph_eligible_only=args.graph_eligible_only)
        estimate = verify.dry_run(rows, claims, args.batch_size)
        longest = max(rows, key=lambda row: len(row["text"]), default=None)
        crowded = max(claims, key=lambda key: len(claims[key]), default=None)
        estimate["longest_passage"] = {"row_id": longest["row_id"], "characters": len(longest["text"])} if longest else None
        estimate["most_claims"] = {"row_id": crowded, "claims": len(claims[crowded])} if crowded else None
        print(json.dumps(estimate, indent=1))
        return 0
    client, model, _ = llm_arm.client_for(args.model)
    digest = hashlib.sha256(raw).hexdigest()
    out = verdicts_path(path, model)
    with exclusive(out.parent, out.name):
        previous = read_verdicts(out, digest) if args.retry_failed else None
        if not args.retry_failed and out.exists():
            try:
                saved = json.loads(out.read_text(encoding="utf-8"))
                if saved.get("links_sha256") == digest and saved.get("complete"):
                    previous = saved
            except (OSError, ValueError):
                pass
        eligible = previous.get("graph_eligible_only", False) if previous is not None else args.graph_eligible_only
        rows, claims, owners = work(slots, graph_eligible_only=eligible)
        if args.retry_failed:
            return retry_failed(out, digest, (rows, claims, owners), client, model, llm_arm.CACHE, args.batch_size, args.jobs)
        result = verify.verify(rows, claims, client, model, llm_arm.CACHE, args.batch_size, args.jobs)
        by_link = verdicts_by_link(result["verdicts"], owners)
        counts = Counter(v["verdict"] for links in by_link.values() for v in links.values())
        saved = {"prompt_version": verify.PROMPT_VERSION, "model": model, "code_tag": arm_tags.tag("verify_corpus"),
                 "links": path.name, "links_sha256": digest, "complete": True, "failed": result["failed"],
                 "counts": dict(sorted(counts.items())), "verdicts": by_link, "graph_eligible_only": eligible}
        write_atomically(out, (json.dumps(saved, indent=1, ensure_ascii=False) + "\n").encode())
    print(f"{result['claims']} claim(s), {result['requests']} request(s). Verdicts: {json.dumps(dict(counts))}")
    if result["failed"]:
        print(f"Partial: {result['failed']} claim(s) got no valid verdict; they load as not_checked. Run again to ask again.")
    print(f"Verdicts: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
