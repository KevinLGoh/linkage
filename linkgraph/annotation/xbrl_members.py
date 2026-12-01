"""The customers a filing's Inline XBRL tags: named by the filing's own label linkbase, and sorted by a model into one
company, several companies, one company it does not name, or none.

    SEC_USER_AGENT="..." python3 -m linkgraph.annotation.xbrl_members --fetch
    python3 -m linkgraph.annotation.xbrl_members --judge --model SPEC [--price-as PROFILE] --budget USD
    python3 -m linkgraph.annotation.xbrl_members         # offline: how many member names are judged

Each mode covers semis_manifest.json and semis_all_manifest.json, or the manifests named with --manifest (repeatable).
--fetch saves each Inline XBRL filing's label linkbase (its EX-101.LAB document) beside the filing's documents, and pins
it in the filing's entry in each manifest under `label_linkbase`. A pinned linkbase is never replaced: different bytes are
an error. --judge asks once per distinct member label whether it names one company, several or none (llm/judge.py), caches
each answer under llm_cache/xbrl_members/ and records there the model it asked. corpus_links reads only that cache.

Run --fetch first. A member judged before its filing's linkbase is saved is judged by the name read from its id, and
once the label arrives that label waits for a judgement of its own."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Callable, Mapping

from ..core.errors import LinkgraphError
from ..llm import judge
from ..sources.sec import filings as index, transport
from ..sources.sec.delivery import content_sha256
from ..structured import member_labels
from ..structured.facts import customer_members
from .fetch_corpus import parse_index_page
from .fetch_semis import ALL_MANIFEST_NAME, MANIFEST_NAME, _load_manifest, _save_manifest, _write_atomically, exclusive

LABEL_LINKBASE = "EX-101.LAB"
CACHE = Path("llm_cache") / "xbrl_members"
MODEL_RECORD = "model.json"
ONE, SEVERAL, UNNAMED, ANONYMOUS = "one_company", "several_companies", "unnamed_company", "anonymous"
AWAITING, INVALID = "awaiting_judgement", "invalid_judgement"
SYSTEM = """You read the label a company gave one member of the major-customers axis in its XBRL financial statements:
a customer for which it reports a share of its revenue or receivables. Judge from the label alone. Do not use what you
know about any company.

Give one kind:
- one_company: the label names one specific company, alone or with its affiliates or subsidiaries, such as "Apple Inc."
  or "Arrow Electronics and Affiliates"
- several_companies: the label names two or more specific companies. Give each one in companies, copied exactly as the
  label writes it
- unnamed_company: the label stands for one specific company without naming it, known only by a letter, number or
  rank, such as "Customer A", "Distributor 1" or "Second Largest Customer"
- anonymous: the label stands for no one company: a group or total of customers, such as "Other Customers",
  "Authorized Distributors" or "Ten Largest Customers", or anything that is not a company, such as a product, segment
  or region

Call record_member once."""
TOOL = {
    "name": "record_member",
    "description": "Record what the member label names.",
    "input_schema": {"type": "object", "required": ["kind"], "properties": {
        "kind": {"type": "string", "enum": [ONE, SEVERAL, UNNAMED, ANONYMOUS]},
        "companies": {"type": "array", "items": {"type": "string"},
                      "description": "several_companies only: each company the label names, as the label writes it"}}},
}
QUESTION = judge.Question("xbrl_member", SYSTEM, TOOL)


def member_name(member: str, labels: Mapping[str, str]) -> str:
    """The member's standard label where the filing's linkbase is saved and has one. Otherwise the member id split at its
    capitals: 'crus:LuxsharePrecisionMember' to 'Luxshare Precision', 'amat:SamsungElectronicsCo.Ltd.Member' to
    'Samsung Electronics Co. Ltd.'"""
    label = member_labels.member_label(member, labels)
    if label:
        return label
    local = member.split(":")[-1].removesuffix("Member")
    return re.sub(r"(?<=[a-z.])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", local).strip()


# ---------------------------------------------------------------- the label linkbase

def _primary_folder(entry: Mapping[str, Any]) -> Path:
    return Path(entry["documents"][0]["path"]).parent


def fetch_label_linkbase(root: Path, entry: dict[str, Any], http_get: Callable[..., bytes] = transport.http_get,
                         known: Mapping[str, Mapping[str, Any]] | None = None) -> str:
    """Save and pin one filing's label linkbase, as listed in its filing index: "saved", "pinned" when the pinned file is
    already on disk, or "none listed". `known` holds pins by accession from another manifest, taken over when the file
    they pin is on disk and matches.

    Raises:
        LinkgraphError: the bytes on disk or fetched differ from the pin, or SEC refuses a request.
    """
    other = (known or {}).get(entry["accession"])
    if not entry.get("label_linkbase") and other and (root / other["path"]).is_file():
        entry["label_linkbase"] = dict(other)
    pinned = entry.get("label_linkbase")
    if pinned and (root / pinned["path"]).is_file():
        read_label_linkbase(root, entry)
        return "pinned"
    base = index.filing_base_url(entry["cik"], entry["accession"])
    listed = [d for d in parse_index_page(http_get(f"{base}/{entry['accession']}-index.htm")) if d["type"].upper() == LABEL_LINKBASE]
    if not listed:
        return "none listed"
    name = listed[0]["name"]
    raw = http_get(f"{base}/{name}", use_cache=False)
    digest = content_sha256(raw)
    if pinned and pinned["content_sha256"] != digest:
        raise LinkgraphError(f"{entry['slot']} {name}: SHA-256 {digest} differs from the pinned {pinned['content_sha256']}")
    path = _primary_folder(entry) / name
    _write_atomically(root / path, raw)
    entry["label_linkbase"] = {"name": name, "type": LABEL_LINKBASE, "url": f"{base}/{name}", "path": path.as_posix(),
                               "content_sha256": digest, "size": len(raw)}
    return "saved"


def read_label_linkbase(root: Path, entry: Mapping[str, Any]) -> bytes | None:
    """The filing's pinned label linkbase, or None where none is pinned.

    Raises:
        LinkgraphError: it is pinned but missing, or its bytes differ from the pin.
    """
    pinned = entry.get("label_linkbase")
    if not pinned:
        return None
    path = root / pinned["path"]
    if not path.is_file():
        raise LinkgraphError(f"{entry['slot']}: {pinned['path']} is pinned but not on disk; run xbrl_members --fetch")
    raw = path.read_bytes()
    if content_sha256(raw) != pinned["content_sha256"]:
        raise LinkgraphError(f"{path} differs from its pin: it was changed after it was fetched")
    return raw


def saved_labels(root: Path, entry: Mapping[str, Any]) -> dict[str, str]:
    """The standard labels of the filing's pinned linkbase, by element id; empty where none is pinned."""
    raw = read_label_linkbase(root, entry)
    return member_labels.standard_labels(raw) if raw is not None else {}


def _inline_entries(manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    # corpus_links reads facts from every filing, but only filings flagged Inline XBRL have any in the cached corpus.
    return [e for _, e in sorted(manifest["slots"].items()) if e.get("status") == "ok" and e.get("is_inline_xbrl")]


def fetch(root: Path, manifest_names: list[str], http_get: Callable[..., bytes] = transport.http_get) -> int:
    """Pin the label linkbase of every Inline XBRL filing in each manifest. A filing in two manifests is fetched once."""
    known: dict[str, dict[str, Any]] = {}
    failed = 0
    for manifest_name in manifest_names:
        manifest = _load_manifest(root, manifest_name)
        counts: Counter[str] = Counter()
        for entry in _inline_entries(manifest):
            before = entry.get("label_linkbase")
            try:
                outcome = fetch_label_linkbase(root, entry, http_get, known)
            except LinkgraphError as exc:
                outcome = "failed"
                print(f"FAILED  {entry['slot']:24} {exc}", flush=True)
            counts[outcome] += 1
            if entry.get("label_linkbase"):
                known[entry["accession"]] = entry["label_linkbase"]
            if entry.get("label_linkbase") != before:
                _save_manifest(root, manifest, manifest_name)
            if outcome == "saved":
                print(f"saved   {entry['slot']:24} {entry['label_linkbase']['name']}", flush=True)
            elif outcome == "none listed":
                print(f"none    {entry['slot']:24} the filing index lists no {LABEL_LINKBASE}", flush=True)
        failed += counts["failed"]
        print(f"Label linkbases in {manifest_name}: {json.dumps(dict(sorted(counts.items())))}\n", flush=True)
    return 1 if failed else 0


# ---------------------------------------------------------------- the judgement

def cache_folder(root: Path) -> Path:
    return root / CACHE


def judged_model(root: Path) -> str | None:
    """The model whose answers corpus_links reads: the one --judge last asked."""
    record = cache_folder(root) / MODEL_RECORD
    return json.loads(record.read_text(encoding="utf-8"))["model"] if record.exists() else None


def _squeezed(text: str) -> str:
    return " ".join(text.split()).casefold()


def counterparties(answer: Mapping[str, Any] | None, text: str) -> tuple[str, list[str]]:
    """What a cached answer about `text` makes of it: its kind and the companies to link. An answer that names a company the
    text does not contain, or gives a kind outside the tool's, is INVALID, never a link."""
    if answer is None:
        return AWAITING, []
    kind = answer.get("kind")
    if kind == ONE:
        return ONE, [text]
    if kind in (UNNAMED, ANONYMOUS):
        return kind, []
    names = [n.strip() for n in answer.get("companies") or [] if isinstance(n, str) and n.strip()]
    if kind == SEVERAL and len(names) >= 2 and all(_squeezed(n) in _squeezed(text) for n in names):
        return SEVERAL, list(dict.fromkeys(names))
    return INVALID, []


def judgement(root: Path, text: str) -> tuple[str, list[str]]:
    """The cached judgement of one member's text, from the cache alone."""
    model = judged_model(root)
    answer = judge.cached(QUESTION, model, text, cache_folder(root)) if model else None
    return counterparties(answer, text)


def filing_member_names(root: Path, entry: Mapping[str, Any]) -> dict[str, str]:
    """Each customer member the filing's primary document tags, with the name it is judged and linked by."""
    primary = entry["documents"][0]
    found = customer_members((root / primary["path"]).read_bytes(), primary["name"]) or {}
    labels = saved_labels(root, entry)
    return {member: member_name(member, labels) for member in found.get("customer_members", {})}


def customer_links(root: Path, entry: Mapping[str, Any], members: Mapping[str, list[str]]) -> tuple[list[tuple[str, str, list[str]]], Counter[str]]:
    """The links a filing's customer members make, as (counterparty, member, benchmarks), and how many members had each
    judgement. Read from the judgement cache alone: a member no model has judged yet links nothing and counts as AWAITING."""
    labels = saved_labels(root, entry) if members else {}
    links: list[tuple[str, str, list[str]]] = []
    kinds: Counter[str] = Counter()
    for member, bases in members.items():
        kind, names = judgement(root, member_name(member, labels))
        kinds[kind] += 1
        links += [(name, member, bases) for name in names]
    return links, kinds


def anonymous_members(root: Path, entry: Mapping[str, Any], members: Mapping[str, list[str]]) -> list[tuple[str, str, list[str]]]:
    """The customer members judged to stand for one company the label does not name, as (label, member, benchmarks): the
    filing reports a share for a customer it does not identify, so the graph keeps the label as a record and makes no node
    of it. Groups, totals and members that are no company are neither linked nor kept."""
    labels = saved_labels(root, entry) if members else {}
    out = []
    for member, bases in members.items():
        name = member_name(member, labels)
        if judgement(root, name)[0] == UNNAMED:
            out.append((name, member, list(bases)))
    return out


def corpus_member_names(root: Path, manifest_names: list[str]) -> set[str]:
    """The distinct names the manifests' Inline XBRL filings tag customers by, as corpus_links judges and links them."""
    return {name for manifest_name in manifest_names for entry in _inline_entries(_load_manifest(root, manifest_name))
            for name in filing_member_names(root, entry).values()}


def judge_members(names: set[str], root: Path, client: Any, model: str, price: Any, budget: float) -> judge.Asked:
    asked = judge.ask(QUESTION, sorted(names), client, model, price, budget, cache_folder(root))
    (cache_folder(root) / MODEL_RECORD).write_text(json.dumps({"model": model, "version": QUESTION.version}) + "\n", encoding="utf-8")
    return asked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true", help="save and pin each Inline XBRL filing's label linkbase; needs SEC_USER_AGENT")
    mode.add_argument("--judge", action="store_true", help="ask the model about each member label not yet judged")
    parser.add_argument("--manifest", action="append", help=f"a manifest under --root, repeatable (default: {MANIFEST_NAME} and {ALL_MANIFEST_NAME})")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    parser.add_argument("--model", help="with --judge: the model to ask, such as openrouter:<model>")
    parser.add_argument("--budget", type=float, default=0.0, help="with --judge: most US$ this run may spend on new requests")
    parser.add_argument("--price-as", help="with --judge: a model in llm/model.py whose prices cost the requests")
    args = parser.parse_args(argv)
    manifests = args.manifest or [MANIFEST_NAME, ALL_MANIFEST_NAME]
    if args.fetch:
        with ExitStack() as locks:
            for name in manifests:
                locks.enter_context(exclusive(args.root, name))
            return fetch(args.root, manifests)
    if args.judge:
        if not args.model:
            parser.error("--judge needs --model")
        from ..extract import llm_arm
        from ..llm.model import PROFILES
        client, model, profile = llm_arm.client_for(args.model)
        price = PROFILES[args.price_as] if args.price_as else profile
        if price is None or not price.priced:
            raise SystemExit(f"{args.model}: no prices known; pass --price-as, such as claude-haiku-5-5")
    names = corpus_member_names(args.root, manifests)
    if args.judge:
        asked = judge_members(names, args.root, client, model, price, args.budget)
        print(f"{len(asked.answers)} distinct member label(s), {asked.requests} request(s), ${asked.spent_usd:.4f}; "
              f"{asked.unasked} left for the budget, {sum(a is None for a in asked.answers.values()) - asked.unasked} without a usable answer.")
    counts = Counter(judgement(args.root, name)[0] for name in names)
    print(f"Member labels by judgement ({judged_model(args.root) or 'no model recorded'}): {json.dumps(dict(sorted(counts.items())))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
