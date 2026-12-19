"""Fit a current-report passage filter and evaluate it on saved 8-Ks without model calls."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Any

from ..core.files import write_atomically
from ..reference.names import words
from . import passage_filter as pf

ROOT = Path(__file__).resolve().parent.parent / "annotation"
MANIFEST = "semis_8k_manifest.json"
LINKS = "semis_8k_links.json"
VERDICTS = "semis_8k_links.verdicts.gpt-6-luna.verify-fed008a29b9b.json"
MIN_RETENTION = {"named": 0.98, "new_names": 0.95, "unnamed_figures": 0.95, "ownership": 0.95}
MIN_TOKEN_SAVING = 0.10
COMMERCIAL_ROLES = frozenset(("customer", "supplier", "competitor", "partner"))


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path: Path, value: Any) -> None:
    write_atomically(path, (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode())


def baseline_from_file(path: Path) -> pf.PassageFilter:
    saved = read(path)
    names = pf.KnownNames(set(map(tuple, saved["listed"])),
                          {tuple(name): date for name, date in saved["first_public"]})
    return pf.PassageFilter(names, pf.Similarity(**saved["similarity"]), saved["cutoff"])


@dataclass
class CurrentReportFilter:
    baseline: pf.PassageFilter
    context: pf.Similarity
    cutoff: float

    def reason(self, text: str, day: str) -> str | None:
        return self.baseline.reason(text, day) or ("relationship context" if self.context.score(text) >= self.cutoff else None)


def filing_day(entry: dict) -> str:
    return (entry.get("acceptance_datetime") or entry["filing_date"])[:10]


def targets(slot: str, entry: dict, verdicts: dict, day: str, names: pf.KnownNames) -> dict[str, set[tuple]]:
    """Unique checked relationships, including newly named commercial counterparties and ownership."""
    out = defaultdict(set)
    for ordinal, link in enumerate(entry["links"]):
        verdict = verdicts.get(str(ordinal), {})
        if (link["source"] != "llm" or not link.get("source_check") or link["status"] == "negated"
                or verdict.get("verdict") not in ("supported", "wrong_status")):
            continue
        key = f"{link['source']}:{link['narrative_id']}"
        if verdict.get("kind") == "company":
            name = words(link["counterparty"])
            value = (slot, name, link["role"])
            if link["role"] in COMMERCIAL_ROLES:
                out[key].add(("named", value))
                if name not in names.listed and names.first_public.get(name, "9999")[:10] >= day:
                    out[key].add(("new_names", value))
            elif link["role"] in ("parent", "subsidiary"):
                out[key].add(("ownership", value))
        elif verdict.get("kind") == "unnamed_company" and any(c.isdigit() for c in link.get("exposure") or ""):
            out[key].add(("unnamed_figures", (slot, link["role"], link["exposure"].casefold())))
    return dict(out)


def observation_rows(slots: list[str], manifest: dict, links: dict, verdicts: dict,
                     baseline: pf.PassageFilter, context: pf.Similarity) -> list[tuple]:
    rows = []
    for slot in slots:
        entry = links[slot]
        day = filing_day(manifest[slot])
        wanted = targets(slot, entry, verdicts.get(slot, {}), day, baseline.names)
        for key, edges in wanted.items():
            text = entry["passages"][key]["text"]
            rows.append((bool(baseline.reason(text, day)), context.score(text), edges))
    return rows


def retention(rows: list[tuple], cutoff: float) -> dict:
    expected, kept = defaultdict(set), defaultdict(set)
    for baseline, score, edges in rows:
        for kind, edge in edges:
            expected[kind].add(edge)
            if baseline or score >= cutoff:
                kept[kind].add(edge)
    return {kind: {"kept": len(kept[kind]), "of": len(expected[kind]),
                   "share": len(kept[kind]) / len(expected[kind]) if expected[kind] else None}
            for kind in MIN_RETENTION}


def retention_passes(result: dict) -> bool:
    # A sample with no named or new-name claims cannot validate a new-name filter.
    return (all(result[k]["of"] for k in ("named", "new_names"))
            and all(row["share"] is None or row["share"] >= MIN_RETENTION[k] for k, row in result.items()))


def fit(baseline: pf.PassageFilter, manifest: dict, links: dict, verdicts: dict) -> tuple[CurrentReportFilter, list[str], dict]:
    by_filer = defaultdict(list)
    for slot in sorted(links):
        by_filer[manifest[slot]["anchor"]].append(slot)
    filers = list(by_filer)
    random.Random(20261218).shuffle(filers)
    n = len(filers)
    train, calibration, test = filers[:n // 2], filers[n // 2:3 * n // 4], filers[3 * n // 4:]

    def sample(filers: list[str], limit: int = 1400) -> list[str]:
        slots = sorted(slot for filer in filers for slot in by_filer[filer])
        return random.Random(20261217).sample(slots, min(limit, len(slots)))

    centroid = defaultdict(float)
    examples = 0
    for filer in train:
        for slot in by_filer[filer]:
            entry = links[slot]
            for key in targets(slot, entry, verdicts.get(slot, {}), filing_day(manifest[slot]), baseline.names):
                for word, weight in baseline.similarity.vector(entry["passages"][key]["text"]).items():
                    centroid[word] += weight
                examples += 1
    norm = math.sqrt(sum(weight * weight for weight in centroid.values()))
    if not norm:
        raise ValueError("No checked current-report relationships to fit the context model.")
    context = pf.Similarity(baseline.similarity.idf, baseline.similarity.unseen,
                            {word: weight / norm for word, weight in centroid.items()})
    calibration_slots = sample(calibration)
    rows = observation_rows(calibration_slots, manifest, links, verdicts, baseline, context)
    candidates = (i / 1000 for i in range(500, 0, -5))
    cutoff = next((threshold for threshold in candidates if retention_passes(retention(rows, threshold))), 0.0)
    model = CurrentReportFilter(baseline, context, cutoff)
    test_slots = sample(test)
    held = observation_rows(test_slots, manifest, links, verdicts, baseline, context)
    report = {
        "training": {"filers": len(train), "positive_passages": examples},
        "calibration": {"filers": len(calibration), "filings": len(calibration_slots),
                        "baseline": retention(rows, math.inf), "enhanced": retention(rows, cutoff)},
        "held_out": {"filers": len(test), "filings": len(test_slots),
                     "baseline": retention(held, math.inf), "enhanced": retention(held, cutoff)},
    }
    return model, test_slots, report


def filing_rows(entry: dict, *, root: Path) -> list[dict[str, str]]:
    from . import form_reports
    day = filing_day(entry)
    return [{**p.row(entry["company"]), "day": day} for p in form_reports.filing_passages(root, entry)]


def token_evaluation(root: Path, entries: list[dict], model: CurrentReportFilter, jobs: int) -> dict:
    """Read each complete pinned filing and estimate the batched input tokens after exact passage deduplication."""
    from . import llm_arm, model_arm
    full, selected, baseline = {}, {}, {}
    scan = partial(filing_rows, root=root)
    with ProcessPoolExecutor(max_workers=jobs) as pool:
        for number, rows in enumerate(pool.map(scan, entries, chunksize=4), 1):
            for row in rows:
                prompt = llm_arm.prompt_text(row)
                full[prompt] = row
                if model.baseline.reason(row["text"], row["day"]):
                    baseline[prompt] = row
                if model.reason(row["text"], row["day"]):
                    selected[prompt] = row
            if number % 50 == 0 or number == len(entries):
                print(f"Read {number:,}/{len(entries):,} complete filings offline.", flush=True)
    before = model_arm.dry_run(list(full.values()))
    original = model_arm.dry_run(list(baseline.values()))
    after = model_arm.dry_run(list(selected.values()))
    saved = before["input_tokens"] - after["input_tokens"]
    return {"filings": len(entries), "full": before, "baseline": original, "enhanced": after,
            "saved_input_tokens": saved, "saved_share": saved / before["input_tokens"] if before["input_tokens"] else 0}


def verification_savings(root: Path) -> dict:
    from ..annotation import verify_corpus
    from . import verify
    names = ("corpus_wave1_pilot_annual_links.json", LINKS, "semis_10q_links.json")
    report = {}
    for name in names:
        slots = read(root / name)
        before = verify_corpus.work(slots)
        after = verify_corpus.work(slots, graph_eligible_only=True)
        all_claims = verify.dry_run(before[0], before[1])
        eligible = verify.dry_run(after[0], after[1])
        report[name] = {"before": all_claims, "after": eligible,
                        "saved_input_tokens": all_claims["input_tokens"] - eligible["input_tokens"],
                        "saved_share": 1 - eligible["input_tokens"] / all_claims["input_tokens"]}
    return report


def evaluate(root: Path, baseline_path: Path, output: Path, filings: int, jobs: int, cited_only: bool) -> dict:
    baseline = baseline_from_file(baseline_path)
    manifest = read(root / MANIFEST)["slots"]
    links = read(root / LINKS)
    saved = read(root / VERDICTS)
    if saved["links_sha256"] != digest(root / LINKS):
        raise ValueError("The saved 8-K verdicts do not match their links.")
    model, held, report = fit(baseline, manifest, links, saved["verdicts"])
    report["baseline_sha256"] = digest(baseline_path)
    report["links_sha256"] = saved["links_sha256"]
    report["verdicts_sha256"] = digest(root / VERDICTS)
    report["cutoff"] = model.cutoff
    report["centroid"] = model.context.centroid
    report["accepted"] = False
    report["token_evaluation"] = None
    if not cited_only:
        baseline.names._by_date.clear()
        entries = [manifest[slot] for slot in random.Random(20261219).sample(held, min(filings, len(held)))]
        report["token_evaluation"] = token_evaluation(root, entries, model, jobs)
        report["verification_savings"] = verification_savings(root)
        report["accepted"] = (retention_passes(report["held_out"]["enhanced"])
                              and report["token_evaluation"]["saved_share"] >= MIN_TOKEN_SAVING)
    save(output, report)
    return report


def approved_filter(baseline: pf.PassageFilter, baseline_path: Path, report: dict) -> CurrentReportFilter:
    if (not report.get("accepted") or report.get("baseline_sha256") != digest(baseline_path)
            or report.get("links_sha256") != digest(baseline_path.parent / LINKS)
            or report.get("verdicts_sha256") != digest(baseline_path.parent / VERDICTS)
            or not retention_passes(report["held_out"]["enhanced"])
            or report["token_evaluation"]["saved_share"] < MIN_TOKEN_SAVING):
        raise ValueError("The offline current-report filter evaluation has not passed.")
    context = pf.Similarity(baseline.similarity.idf, baseline.similarity.unseen, report["centroid"])
    return CurrentReportFilter(baseline, context, report["cutoff"])


def identity(report: dict) -> str:
    """The parameters that determine which passages the filter keeps."""
    settings = {field: report[field] for field in ("baseline_sha256", "cutoff", "centroid")}
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def evaluate_new_form(root: Path, entries: list[dict], links_path: Path, verdicts_path: Path,
                      model: CurrentReportFilter, jobs: int) -> dict:
    """Validate a fixed filter on fully extracted and checked filings of another form."""
    manifest = {entry["slot"]: entry for entry in entries}
    links = read(links_path)
    saved = read(verdicts_path)
    if saved["links_sha256"] != digest(links_path) or set(links) != set(manifest):
        raise ValueError("The full-read sample and its verdicts do not match.")
    observations = observation_rows(list(manifest), manifest, links, saved["verdicts"], model.baseline, model.context)
    kept = retention(observations, model.cutoff)
    tokens = token_evaluation(root, entries, model, jobs)
    return {"baseline": retention(observations, math.inf), "enhanced": kept, "token_evaluation": tokens,
            "accepted": retention_passes(kept) and tokens["saved_share"] >= MIN_TOKEN_SAVING}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--baseline", type=Path, default=ROOT / "wave1_pilot_filter.json")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--filings", type=int, default=300, help="complete held-out filings to read for token measurement")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--cited-only", action="store_true", help="measure checked relationship retention; no complete-filing token estimate")
    args = parser.parse_args()
    if args.filings < 1 or args.jobs < 1:
        parser.error("filing and worker counts must be positive")
    output = args.out or args.root / ("wave1_pilot_current_filter_cited.json" if args.cited_only
                                      else "wave1_pilot_current_filter.json")
    report = evaluate(args.root, args.baseline, output, args.filings, args.jobs, args.cited_only)
    print(json.dumps({key: value for key, value in report.items() if key != "centroid"}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
