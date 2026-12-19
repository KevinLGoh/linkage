"""The page's data as compressed chunks, so the viewer decodes only what the view needs.

The page stays one file that opens without a server, so nothing can be fetched later. Instead each chunk is compressed JSON
held as base64 text, which costs the browser almost nothing until the viewer decodes it. `core` is read when the page
opens, with one snapshot. The rest wait: each other snapshot until its cutoff is shown, each block of claims until a company or
link citing it is opened, and Exhibit 21 ownership until that link type is switched on. `frontend/src/packed.ts` reads this format."""

from __future__ import annotations

import base64
import json
import zlib
from typing import Any, Iterable, Mapping

# Read whole from a snapshot when its cutoff is shown; `cutoff` itself is in the core, as the timeline lists every one.
SNAPSHOT_FIELDS = ("communities_by", "communities", "nodes", "edges")
CHUNKED = ("snapshots", "claims", "unnamed", "owns")
# Opening a company decodes the blocks it cites: smaller blocks open faster but compress a little worse.
CLAIMS_PER_BLOCK = 4000


def _encode(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return base64.b64encode(zlib.compress(text.encode("utf-8"), 9)).decode("ascii")


def _decode(text: str) -> Any:
    return json.loads(zlib.decompress(base64.b64decode(text)))


def companies(snapshots: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """What the page searches without opening a snapshot: each company's latest label, kind and CIK, the most links it has
    at any cutoff, and its other names from every cutoff."""
    found: dict[str, dict[str, Any]] = {}
    for snapshot in snapshots:
        degree: dict[str, int] = {}
        for edge in snapshot["edges"]:
            for node in (edge["source"], edge["target"]):
                degree[node] = degree.get(node, 0) + 1
        for node in snapshot["nodes"]:
            before = found.get(node["id"], {"degree": 0, "aliases": []})
            found[node["id"]] = {
                **{key: node[key] for key in ("id", "label", "kind", "cik") if key in node},
                "degree": max(before["degree"], degree.get(node["id"], 0)),
                "aliases": list(dict.fromkeys([*before["aliases"], *node.get("aliases", [])]))}
    return list(found.values())


def _claim_blocks(claims: Mapping[str, Mapping[str, Any]]) -> list[dict[str, list[int]]]:
    """Each block's filings and the claims each makes. The graph needs this for every claim, as a filing dates its claims,
    and the quotes for few. Filings go in id order, which keeps one filer's together, since a company is mostly cited by
    its own."""
    documents: dict[str, list[int]] = {}
    for claim_id, claim in claims.items():
        documents.setdefault(claim["document_id"], []).append(int(claim_id))
    blocks: list[dict[str, list[int]]] = []
    held = CLAIMS_PER_BLOCK
    for document, ids in sorted(documents.items()):
        if held >= CLAIMS_PER_BLOCK:
            blocks.append({})
            held = 0
        blocks[-1][document] = ids
        held += len(ids)
    return blocks


def _claim_chunks(prefix: str, claims: Mapping[str, Any], blocks: list[dict[str, list[int]]]) -> dict[str, str]:
    return {f"{prefix}-{i}": _encode({str(claim): claims[str(claim)] for ids in block.values() for claim in ids})
            for i, block in enumerate(blocks)}


def _read_claims(prefix: str, chunks: Mapping[str, str], blocks: list[Any]) -> dict[str, Any]:
    return {claim: value for i in range(len(blocks)) for claim, value in _decode(chunks[f"{prefix}-{i}"]).items()}


def pack(data: Mapping[str, Any]) -> dict[str, Any]:
    """`view.payload`'s data as `core` and `chunks`."""
    chunks = {f"snapshot-{i}": _encode({key: snapshot[key] for key in SNAPSHOT_FIELDS})
              for i, snapshot in enumerate(data["snapshots"])}
    blocks = _claim_blocks(data["claims"])
    chunks.update(_claim_chunks("claims", data["claims"], blocks))
    chunks["unnamed"] = _encode(data["unnamed"])
    core = {**{key: value for key, value in data.items() if key not in CHUNKED},
            "cutoffs": [snapshot["cutoff"] for snapshot in data["snapshots"]],
            "companies": companies(data["snapshots"]), "claim_blocks": blocks}
    if "owns" in data:
        owns = data["owns"]
        blocks = _claim_blocks(owns["claims"])
        chunks["owns"] = _encode({"companies": companies(owns["snapshots"]), "claim_blocks": blocks})
        chunks.update(_claim_chunks("owns-claims", owns["claims"], blocks))
        chunks.update({f"owns-snapshot-{i}": _encode(snapshot) for i, snapshot in enumerate(owns["snapshots"])})
    return {"core": _encode(core), "chunks": chunks}


def unpack(packed: Mapping[str, Any]) -> dict[str, Any]:
    """The data `pack` was given."""
    core, chunks = _decode(packed["core"]), packed["chunks"]
    cutoffs, blocks = core.pop("cutoffs"), core.pop("claim_blocks")
    del core["companies"]
    data = {**core, "claims": _read_claims("claims", chunks, blocks), "unnamed": _decode(chunks["unnamed"]),
            "snapshots": [{"cutoff": cutoff, **_decode(chunks[f"snapshot-{i}"])} for i, cutoff in enumerate(cutoffs)]}
    if "owns" in chunks:
        data["owns"] = {"claims": _read_claims("owns-claims", chunks, _decode(chunks["owns"])["claim_blocks"]),
                        "snapshots": [_decode(chunks[f"owns-snapshot-{i}"]) for i in range(len(cutoffs))]}
    return data
