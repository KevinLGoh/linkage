"""Score the pipeline's links against the owner's whole-document annotation of the recall sheet, filing by filing (PLAN.md,
Annotation: end-to-end recall on independently annotated documents).

    python3 -m linkgraph.annotation.score_recall [SHEET] [--links FILE] [--allow-changed]
    python3 -m linkgraph.annotation.score_recall [SHEET] --reading relations_<name>_reading_<index>.json

SHEET defaults to labels/relations_recall.csv. Its freeze is read from beside it, under the names eval_sheets gives it:
relations_<name>_documents.json (the corpus pass's links in its filings, and the hash of semis_all_links.json),
relations_<name>_arm_tags.json (the code tags and the rules' hash) and predictions_rules_<name>.json (the rules' row-by-row
predictions). The owner's document annotation is the reference for recall, and the row sheet (score_relations) for
precision, so the pipeline's links the owner did not label are listed for precision review, never counted wrong.

Units. A filing's relationship counts once, however many passages name it: the owner labels a firm in every passage that
names it, and the corpus pass gives a link per passage. On each side an entry joins the first earlier relationship of its
role whose first spelling is the same firm by score_relations.same_firm, or else starts one. same_firm is not transitive
("SK" meets "SK hynix" and "SK Telecom"), so a relationship is compared under its first spelling only: the owner's in sheet
order, the pipeline's in link order. Unnamed entries count toward nothing, as in score_relations. An EX-21 row is labelled
as a count, so it is compared with the number of EX-21 links, and those links are never listed for review.

Matching is score_relations.score's: a pipeline relationship matches the first unmatched owner relationship with the same
role and the same firm, and an owner relationship is matched at most once. Each filing's counts are checked against
score_relations.supply_scores on one row holding the filing's relationships, and scoring stops if they differ. Since a
relationship is matched under its first spelling, an owner relationship left unmatched is then compared, spelling by
spelling, with every pipeline spelling of its role. One that same_firm accepts counts as found, listed apart; a pipeline
spelling finds at most one owner relationship, and none already found under it. Only filings with every row labelled are
scored; the others are listed with their blank rows.

A miss takes the first class that applies, over every passage the owner labelled it in:
- other role: an unmatched pipeline relationship names the same firm, under any of the owner's spellings, with another role.
- other spelling: a near-miss, never counted as found, since same_firm rejects it. An unmatched pipeline relationship of the
  same role with a spelling that holds one of the owner's as a run of whole words or is held in one ("Hynix" and "SK
  hynix"), or that comes from a passage the owner labelled it in.
- table: every passage it is labelled in is a table row. The corpus pass reads only customer tables, row by row: those whose
  sheet row opens with the table's introduction. A table block carries no passage text, so no rule reads any other table.
- rules silent: it is labelled in a text passage and the rules drew no link from any such passage. The corpus pass reads
  every passage of the primary document, so the section was read.
- other names: the rules drew links from those passages, but none for this firm.
Each miss also says whether the frozen row predictions found it on its rows.

Recall has a 95% Wilson interval, the interval FEASIBILITY.md gives for resolution; score_relations has no interval
function. Relationships cluster by filing, so the interval is narrower than it should be. The weighted figure weights each
filing by the documents file's weight: its year band's eligible filings over those drawn.

The scorer refuses a sheet without its documents file, or one written without the corpus links. Unless --allow-changed, it
also refuses when semis_all_links.json, a code tag or the rules' hash differs from the freeze. With it, it scores the
current links of those filings (the frozen ones if the links file is unchanged or missing) and marks the result as not the
frozen score.

With --reading it scores the links another parser draws from the same filings, as sheet_reading froze them in that file,
each already placed on its sheet row. A table row that parser reads otherwise is classed by its reading, and the rules'
row predictions are those saved beside the file. The heading names the parser and says how many rows were labelled when
the reading was made. The links file and the code tags are not consulted: the reading is its own freeze."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from ..extract import arm_tags, rules
from .check_relations import ROOT, Relation, parse, read_sheet
from .eval_sheets import LINKS, relations_paths
from .relations_sheet import ROW_SEPARATOR, TABLES_FRAME, rules_sha256
from .score_relations import SUPPLY_ROLES, same_firm, supply_scores, words

DEFAULT_SHEET = ROOT / "labels" / "relations_recall.csv"
ROLE_ORDER = ("customer", "supplier", "subsidiary", "parent", "competitor", "partner")
MISS_CLASSES = ("other role", "other spelling", "table", "rules silent", "other names")
Z95 = 1.959963984540054


def wilson(hit: int, total: int, z: float = Z95) -> tuple[float, float] | None:
    """The Wilson score interval for hit of total; None over an empty total."""
    if not total:
        return None
    p, n = hit / total, total
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def ratio_text(hit: int, total: int) -> str:
    interval = wilson(hit, total)
    if interval is None:
        return f"{hit}/{total} (n/a)"
    return f"{hit}/{total} ({hit / total:.1%}; 95% interval {interval[0] * 100:.1f}-{interval[1] * 100:.1f}%)"


def documents_path(sheet: Path) -> Path:
    return sheet.with_name(f"{sheet.stem}_documents.json")


@dataclass
class Mention:
    row: dict[str, str]
    relation: Relation


@dataclass
class Relationship:
    """One relationship of a filing, on one side, under its first spelling; `items` are the owner's mentions or the links."""
    name: str
    role: str
    items: list[Any] = field(default_factory=list)
    names: list[str] = field(default_factory=list)


def grouped(entries: list[tuple[str, str, Any]]) -> list[Relationship]:
    """(name, role, item) entries as relationships, each joining the first earlier one of its role whose first spelling is
    the same firm."""
    out: list[Relationship] = []
    for name, role, item in entries:
        unit = next((u for u in out if u.role == role and same_firm(u.name, name)), None)
        if unit is None:
            unit = Relationship(name, role)
            out.append(unit)
        unit.items.append(item)
        if name not in unit.names:
            unit.names.append(name)
    return out


def match(owner: list[Relationship], pipeline: list[Relationship]) -> dict[int, int]:
    """Owner index to the pipeline index it matched, by score_relations.score's rule."""
    matched: dict[int, int] = {}
    for j, p in enumerate(pipeline):
        hit = next((i for i, g in enumerate(owner) if i not in matched and g.role == p.role and same_firm(g.name, p.name)), None)
        if hit is not None:
            matched[hit] = j
    return matched


def rescue(owner: list[Relationship], pipeline: list[Relationship], matched: Mapping[int, int]) -> dict[int, tuple[int, str]]:
    """Owner relationships the first-spelling match left unmatched that a pipeline spelling of the same role still names,
    by same_firm with any of the owner's spellings: owner index to the pipeline index and spelling. A pipeline spelling, the
    first spelling of a matched relationship included, finds at most one owner relationship, so a short name never finds
    two firms."""
    used = {(j, pipeline[j].name) for j in matched.values()}
    out: dict[int, tuple[int, str]] = {}
    for i, g in enumerate(owner):
        if i in matched:
            continue
        hit = next(((j, n) for j, p in enumerate(pipeline) if p.role == g.role for n in p.names
                    if (j, n) not in used and any(same_firm(s, n) for s in g.names)), None)
        if hit is not None:
            used.add(hit)
            out[i] = hit
    return out


def cross_check(slot: str, owner: list[Relationship], pipeline: list[Relationship], matched: Mapping[int, int]) -> None:
    """Raises RuntimeError when score_relations.supply_scores, on one row holding the filing, counts other matches."""
    first = [g.items[0].relation for g in owner]
    cell = " ;; ".join(" | ".join((g.name, g.role, r.status, r.exposure, r.quote)) for g, r in zip(owner, first)) or "none"
    candidates = [rules.Candidate(p.name, p.role, "current", "", p.name) for p in pipeline]
    theirs = supply_scores([{"row_id": slot, "frame": "recall", "relationships": cell}], lambda _: candidates)["unweighted"]
    supply = [i for i, g in enumerate(owner) if g.role in SUPPLY_ROLES]
    mine = {"gold": len(supply), "found": sum(i in matched for i in supply), "all_gold": len(owner), "all_found": len(matched),
            "predicted": sum(p.role in SUPPLY_ROLES for p in pipeline),
            "true_positive": sum(pipeline[j].role in SUPPLY_ROLES for j in matched.values())}
    differ = {k: (v, theirs[k]) for k, v in mine.items() if theirs[k] != v}
    if differ:
        raise RuntimeError(f"{slot}: the filing match disagrees with score_relations.supply_scores: {differ}")


def _held(a: str, b: str) -> bool:
    """One name's words are a run of the other's: "Hynix" in "SK hynix", "Foxconn" in "Hon Hai Precision (Foxconn)"."""
    x, y = words(a), words(b)
    short, long = sorted((x, y), key=len)
    return bool(short) and any(long[i:i + len(short)] == short for i in range(len(long) - len(short) + 1))


def _intro(row: Mapping[str, str]) -> bool:
    return bool(row["text"].split(ROW_SEPARATOR)[0].strip())


def _rows(mentions: list[Mention]) -> str:
    return ", ".join(dict.fromkeys(m.row["row_id"] for m in mentions))


def classify(owner: Relationship, pipeline: list[Relationship], unmatched: set[int], drew_from: set[str]) -> tuple[str, str]:
    """The miss class of an owner relationship no pipeline relationship matched, and what it rests on."""
    spellings = owner.names
    passages = {m.row["narrative_id"] for m in owner.items} - {""}
    free = [pipeline[j] for j in sorted(unmatched)]
    firm = [p for p in free if any(same_firm(s, n) for s in spellings for n in p.names)]
    other_role = [p for p in firm if p.role != owner.role]
    if other_role:
        return "other role", "; ".join(f"{p.name!r} as {p.role}" for p in other_role)
    near = [p for p in free if p.role == owner.role and (
        any(_held(s, n) for s in spellings for n in p.names) or passages & {link.get("narrative_id") for link in p.items})]
    if near:
        return "other spelling", "; ".join(repr(p.name) for p in near)
    text = [m for m in owner.items if m.row["frame"] != TABLES_FRAME]
    if not text:
        kinds = sorted({"customer table" if _intro(m.row) else "other table, not read" for m in owner.items})
        return "table", f"{', '.join(kinds)}; rows {_rows(owner.items)}"
    sections = ", ".join(sorted({m.row.get("section") or "?" for m in text}))
    if not any(m.row["narrative_id"] in drew_from for m in text):
        return "rules silent", f"no link from rows {_rows(text)} ({sections})"
    return "other names", f"links for other firms from rows {_rows(text)} ({sections})"


def found_on_rows(owner: Relationship, predictions: Mapping[str, list[Mapping[str, str]]] | None) -> bool | None:
    if predictions is None:
        return None
    return any(c.get("role") == owner.role and same_firm(m.relation.counterparty, c.get("counterparty", ""))
               for m in owner.items for c in predictions.get(m.row["row_id"], []))


def score_filing(slot: str, rows: list[dict[str, str]], links: list[dict[str, Any]],
                 predictions: Mapping[str, list[Mapping[str, str]]] | None = None) -> dict[str, Any]:
    """One fully labelled filing: the owner's relationships by role, found and missed, the misses' classes, and the
    pipeline relationships the owner did not label."""
    mentions, unnamed, ex21 = [], 0, None
    for row in rows:
        gold = parse(row.get("relationships", "")) or []
        if row["frame"] == "ex21":
            ex21 = (ex21 or 0) + sum(int(g.quote) for g in gold if g.quote.isdigit())
            continue
        for relation in gold:
            if relation.counterparty.lower() == "unnamed":
                unnamed += 1
            else:
                mentions.append((relation.counterparty, relation.role, Mention(row, relation)))
    owner = grouped(mentions)
    pipeline = grouped([(link["counterparty"], link["role"], link) for link in links])
    matched = match(owner, pipeline)
    cross_check(slot, owner, pipeline, matched)
    rescued = rescue(owner, pipeline, matched)
    unmatched = set(range(len(pipeline))) - set(matched.values()) - {j for j, _ in rescued.values()}
    drew_from = {link.get("narrative_id") for link in links if link.get("source") in ("text", "table") and link.get("narrative_id")}
    on_sheet = {row["narrative_id"]: row["row_id"] for row in rows if row["narrative_id"]}
    misses = []
    for i, g in enumerate(owner):
        if i in matched or i in rescued:
            continue
        kind, detail = classify(g, pipeline, unmatched, drew_from)
        misses.append({"name": g.name, "role": g.role, "class": kind, "detail": detail, "rows": _rows(g.items),
                       "found_on_rows": found_on_rows(g, predictions)})
    candidates = []
    for j in sorted(unmatched):
        p = pipeline[j]
        if all(link.get("source") == "ex21" for link in p.items):
            continue
        where = [on_sheet.get(link.get("narrative_id"), "") or ("XBRL" if link.get("source") == "xbrl" else "off the sheet")
                 for link in p.items]
        candidates.append({"name": p.name, "role": p.role, "where": ", ".join(dict.fromkeys(where)),
                           "sources": "/".join(sorted({link.get("source", "") for link in p.items}))})
    return {"owner": Counter(g.role for g in owner), "found": Counter(owner[i].role for i in [*matched, *rescued]),
            "rescued": [(owner[i].name, owner[i].role, spelling) for i, (_, spelling) in sorted(rescued.items())],
            "unnamed": unnamed, "misses": misses, "candidates": candidates, "pipeline": len(pipeline),
            "ex21": None if ex21 is None else (ex21, sum(link.get("source") == "ex21" for link in links))}


def label_problems(rows: list[dict[str, str]]) -> list[str]:
    out = []
    for row in rows:
        try:
            parse(row.get("relationships", ""))
        except ValueError as error:
            out.append(f"{row['row_id']}: {error}")
    return out


def score(rows: list[dict[str, str]], documents: Mapping[str, Any], links: Mapping[str, list[dict[str, Any]]],
          predictions: Mapping[str, list[Mapping[str, str]]] | None = None) -> dict[str, Any]:
    """Every filing of the documents file, in its order; a filing with a blank row is listed but not scored."""
    by_slot: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_slot.setdefault(row["slot"], []).append(row)
    filings = []
    for document in documents["documents"]:
        slot = document["slot"]
        own = by_slot.get(slot, [])
        blank = sum(parse(r.get("relationships", "")) is None for r in own)
        entry = {"slot": slot, "company": document.get("company", ""), "weight": float(document.get("weight", 1.0)),
                 "rows": len(own), "blank": blank, "scored": bool(own) and not blank}
        if entry["scored"]:
            entry.update(score_filing(slot, own, links.get(slot, []), predictions))
        filings.append(entry)
    return {"filings": filings, "totals": totals([f for f in filings if f["scored"]])}


def totals(scored: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    groups = {**{role: (role,) for role in ROLE_ORDER}, "customers and suppliers": SUPPLY_ROLES, "all roles": ROLE_ORDER}
    out = {}
    for name, roles in groups.items():
        gold = sum(f["owner"][r] for f in scored for r in roles)
        if not gold and name != "customers and suppliers":
            continue
        weighted_gold = sum(f["weight"] * f["owner"][r] for f in scored for r in roles)
        out[name] = {"found": sum(f["found"][r] for f in scored for r in roles), "gold": gold,
                     "weighted_found": sum(f["weight"] * f["found"][r] for f in scored for r in roles), "weighted_gold": weighted_gold}
    return out


def links_changed(documents: Mapping[str, Any], links_path: Path) -> bool:
    return links_path.exists() and hashlib.sha256(links_path.read_bytes()).hexdigest() != documents["links_sha256"]


def freeze_changes(documents: Mapping[str, Any], tags_path: Path, links_path: Path) -> list[str]:
    """How the current pipeline differs from the one the sheet was frozen under; empty when it does not."""
    out = []
    if not links_path.exists():
        out.append(f"{links_path} does not exist, so the frozen links cannot be compared with the current ones")
    elif links_changed(documents, links_path):
        out.append(f"{links_path.name} changed since the sheet was drawn")
    if not tags_path.exists():
        out.append(f"no {tags_path.name}, so the code the links were frozen under is not recorded")
        return out
    record = json.loads(tags_path.read_text(encoding="utf-8"))
    recorded, current = record.get("tags", {}), arm_tags.current()
    changed = sorted(arm for arm in set(recorded) | set(current) if recorded.get(arm) != current.get(arm))
    if changed:
        out.append(f"code tags changed since the freeze: {', '.join(changed)}")
    if record.get("rules_sha256") != rules_sha256():
        out.append("extract/rules.py changed since the freeze")
    return out


def read_reading(path: Path, rows: list[dict[str, str]], documents: Mapping[str, Any],
                 rules_at_draw: str | None) -> tuple[dict[str, Any] | None, str]:
    """Another parser's reading of the sheet's filings as sheet_reading wrote it, or None with why it cannot be scored;
    with it, the line that says what is scored."""
    if not path.exists():
        return None, f"{path} does not exist."
    reading = json.loads(path.read_text(encoding="utf-8"))
    if "pipeline_links" not in reading:
        return None, f"{path.name} holds no links: it is the reading of a sheet of rows, not of whole documents."
    without = sorted({d["slot"] for d in documents["documents"]} - set(reading["pipeline_links"]))
    strangers = sorted({r["row_id"] for r in rows} - set(reading["rows"]))
    if without or strangers:
        return None, f"{path.name} is not a reading of this sheet: it lacks {', '.join([*without, *strangers][:5])}."
    rules_note = "the rules of the draw" if reading.get("rules_sha256") == rules_at_draw else "other rules than the draw's"
    return reading, (f"NOT the score of the pipeline the sheet was drawn with: the links {reading.get('index')} draws from these "
                     f"filings, frozen in {path.name} on {reading.get('recorded')} with {reading.get('rows_labelled_when_read')} "
                     f"row(s) labelled, under {rules_note}.")


def as_read(rows: list[dict[str, str]], reading: Mapping[str, Any]) -> list[dict[str, str]]:
    """The rows with the text the reading's parser gives where it differs, so a table is classed as that parser reads it.
    The labels are the sheet's."""
    return [{**row, "text": reading["rows"][row["row_id"]].get("current_text", row["text"])} for row in rows]


def report(result: Mapping[str, Any], heading: list[str]) -> str:
    lines = [*heading, "", "| Filing | Rows labelled | Found of the owner's relationships | By role, found/owner's | Missed | "
                           "Found under another spelling | Unnamed | Pipeline only | EX-21 labelled / links |",
             "|---|---|---|---|---|---|---|---|---|"]
    for f in result["filings"]:
        if not f["scored"]:
            lines.append(f"| {f['slot']} | {f['rows'] - f['blank']}/{f['rows']}: not scored | | | | | | | |")
            continue
        ex21 = "n/a" if f["ex21"] is None else f"{f['ex21'][0]} / {f['ex21'][1]}"
        owner, found = sum(f["owner"].values()), sum(f["found"].values())
        roles = ", ".join(f"{role} {f['found'][role]}/{f['owner'][role]}" for role in ROLE_ORDER if f["owner"][role]) or "none"
        lines.append(f"| {f['slot']} | {f['rows']}/{f['rows']} | {found}/{owner} | {roles} | {owner - found} | {len(f['rescued'])} | "
                     f"{f['unnamed']} | {len(f['candidates'])} | {ex21} |")
    scored = [f for f in result["filings"] if f["scored"]]
    lines += ["", f"Recall by role, over the {len(scored)} fully labelled filing(s):"]
    for name, t in result["totals"].items():
        weighted = f"{t['weighted_found'] / t['weighted_gold']:.1%}" if t["weighted_gold"] else "n/a"
        lines.append(f"  {name:24} {ratio_text(int(t['found']), int(t['gold'])):48} weighted {weighted}")
    lines.append("  The intervals treat relationships as independent; they cluster by filing, so the intervals are too narrow.")
    rescued = [(f["slot"], r) for f in scored for r in f["rescued"]]
    if rescued:
        lines += ["", "Found under a spelling other than the first one on either side (same firm by score_relations.same_firm):"]
        lines += [f"  {slot}: {name!r} ({role}) as {spelling!r}" for slot, (name, role, spelling) in rescued]
    misses = [(f["slot"], m) for f in scored for m in f["misses"]]
    by_class = Counter(m["class"] for _, m in misses)
    lines += ["", "Misses by class: " + (", ".join(f"{c} {by_class[c]}" for c in MISS_CLASSES if by_class[c]) or "none")]
    for slot, m in misses:
        rows_note = {True: "; the frozen row predictions found it", False: "", None: "; no row predictions saved"}[m["found_on_rows"]]
        lines.append(f"  {slot}: {m['name']!r} ({m['role']}, rows {m['rows']}): {m['class']}: {m['detail']}{rows_note}")
    candidates = [(f["slot"], c) for f in scored for c in f["candidates"]]
    lines += ["", f"Pipeline relationships the owner did not label, for precision review on the row sheet, not counted wrong "
                  f"({len(candidates)}):"]
    lines += [f"  {slot}: {c['name']!r} ({c['role']}, {c['sources']}): {c['where']}" for slot, c in candidates]
    waiting = [f for f in result["filings"] if not f["scored"]]
    if waiting:
        lines += ["", "Not scored, since a row is blank: " + ", ".join(f"{f['slot']} ({f['blank']} blank of {f['rows']})" for f in waiting)]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sheet", type=Path, nargs="?", default=DEFAULT_SHEET)
    parser.add_argument("--links", type=Path, default=ROOT / LINKS, help="the current corpus links, compared with the freeze")
    parser.add_argument("--allow-changed", action="store_true",
                        help="score the current links although the pipeline changed since the freeze; not the frozen score")
    parser.add_argument("--reading", type=Path,
                        help="score the links another parser draws from these filings, as sheet_reading froze them in this file")
    args = parser.parse_args(argv)
    rows = read_sheet(args.sheet)
    _, _, predictions_path, tags_path = relations_paths(args.sheet.parent, args.sheet.stem.removeprefix("relations_"))
    frozen_path = documents_path(args.sheet)
    if not frozen_path.exists():
        print(f"Refused: {frozen_path} does not exist, so the links the pipeline found in these filings were not frozen.")
        return 1
    documents = json.loads(frozen_path.read_text(encoding="utf-8"))
    if "pipeline_links" not in documents or "links_sha256" not in documents:
        print(f"Refused: {frozen_path.name} was written without the corpus links, so there is nothing frozen to score.")
        return 1
    strays = sorted({r["slot"] for r in rows} - {d["slot"] for d in documents["documents"]})
    if strays:
        print(f"Refused: {', '.join(strays)} are on the sheet but not in {frozen_path.name}; it is not this sheet's freeze.")
        return 1
    reading, reading_line = None, ""
    if args.reading:
        rules_at_draw = json.loads(tags_path.read_text(encoding="utf-8")).get("rules_sha256") if tags_path.exists() else None
        reading, reading_line = read_reading(args.reading, rows, documents, rules_at_draw)
        if reading is None:
            print(f"Refused: {reading_line}")
            return 1
    changes = [] if reading else freeze_changes(documents, tags_path, args.links)
    if changes and not args.allow_changed:
        print("Refused: " + "; ".join(changes) + ". Pass --allow-changed to score the current links, which is not the frozen score.")
        return 1
    problems = label_problems(rows)
    if problems:
        print("\n".join(problems) + f"\n{len(problems)} row(s) cannot be read; run check_relations on the sheet.")
        return 1
    labelled = sum(parse(r.get("relationships", "")) is not None for r in rows)
    if not labelled:
        print(f"None of the {len(rows)} rows is labelled yet.")
        return 1
    links = documents["pipeline_links"]
    heading = [f"# Recall on {args.sheet.name}", "", f"{labelled} of {len(rows)} rows labelled."]
    if reading:
        links, rows = reading["pipeline_links"], as_read(rows, reading)
        predictions_path = args.reading.with_name(f"predictions_rules_{args.sheet.stem.removeprefix('relations_')}_{reading.get('index')}.json")
        heading.append(reading_line)
    elif changes:
        if links_changed(documents, args.links):
            current = json.loads(args.links.read_text(encoding="utf-8"))
            links = {slot: current.get(slot, {}).get("links", []) for slot in links}
            source = f"the current {args.links.name}"
        else:
            source = f"the links frozen in {frozen_path.name}"
        heading.append(f"NOT the frozen score: {'; '.join(changes)}. Scored against {source}.")
    else:
        heading.append(f"The frozen score: the links frozen in {frozen_path.name}, under the code tags recorded at the draw.")
    predictions = None
    if predictions_path.exists():
        predictions = json.loads(predictions_path.read_text(encoding="utf-8")).get("predictions", {})
    print(report(score(rows, documents, links, predictions), heading), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
