"""The fetch, extraction, link and verification stages the wave runs for each group of forms."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any

from ..core.files import write_atomically
from ..extract import arm_tags, current_report_filter, form_reports, llm_arm, model_arm, passage_filter, rules, verify
from ..store import load
from . import corpus_links, fetch_forms, fetch_semis, form_links, verify_corpus
from .wave_retries import RetryClient

SHADOW_FILINGS = 20


def save_json(path: Path, value: Any) -> None:
    write_atomically(path, (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode())


def digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@contextmanager
def stage_lock(root: Path, name: str):
    """Reclaim a lock from a dead wave worker while the outer wave lock is held."""
    lock = root / f".{name}.lock"
    try:
        pid = int(lock.read_text())
    except (OSError, ValueError):
        pid = None
    if pid and pid > 0:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            lock.unlink(missing_ok=True)
        except PermissionError:
            pass
    with fetch_semis.exclusive(root, name):
        yield


def read_passages(root: Path, entry: dict) -> list[model_arm.Passage]:
    if entry["form"] in ("10-K", "10-KT"):
        return model_arm.filing_rows(root, entry)[1]
    return form_reports.filing_passages(root, entry)


def scan_filing(entry: dict, *, root: Path, keep: passage_filter.PassageFilter, shadow: set[str],
                model: str, current: current_report_filter.CurrentReportFilter | None = None,
                filtered_forms: frozenset[str] = frozenset()) -> list[dict]:
    form = entry["form"]
    if form in filtered_forms and current is None:
        raise ValueError(f"{form}: filtering requires a validated current-report filter")
    active_filter = current if form in filtered_forms else keep
    whole = entry["slot"] in shadow or (form in fetch_forms.CURRENT_REPORTS and form not in filtered_forms)
    day = form_reports.filing_day(entry)
    rows = [{**p.row(entry["company"]), "slot": entry["slot"]} for p in read_passages(root, entry)
            if whole or active_filter.reason(p.text, day)]
    return model_arm.unanswered(rows, model_arm.cache_folder(root), model)


def extract_chunk(root: Path, entries: list[dict], keep: passage_filter.PassageFilter, shadow: set[str],
                  client: RetryClient, model: str, args: argparse.Namespace,
                  current: current_report_filter.CurrentReportFilter | None = None,
                  filtered_forms: frozenset[str] = frozenset()) -> None:
    scan = partial(scan_filing, root=root, keep=keep, shadow=shadow, model=model,
                   current=current, filtered_forms=filtered_forms)
    with ProcessPoolExecutor(max_workers=args.scan_jobs) as pool:
        rows = [row for missing in pool.map(scan, entries, chunksize=8) for row in missing]
    cache = model_arm.cache_folder(root)
    for limit in (model_arm.BATCH_TOKENS, 2000, 1000):
        result = model_arm.extract(rows, client, model, cache, limit, args.extract_jobs)
        print(f"{result['passages']:,} passages, {result['requests']:,} requests, "
              f"{result['failed']:,} unanswered.", flush=True)
        if not result["failed"]:
            return
    raise SystemExit("Extraction has unanswered passages. Rerun to retry this chunk from the cache.")


def load_filter(root: Path, graph: Path, identity: dict, scope: str) -> passage_filter.PassageFilter:
    path = root / f"{scope}_filter.json"
    if path.exists():
        saved = json.loads(path.read_text())
        if saved["identity"] != identity:
            raise SystemExit("The saved passage filter belongs to another wave input.")
        names = passage_filter.KnownNames(set(map(tuple, saved["listed"])),
                                          {tuple(name): date for name, date in saved["first_public"]})
        return passage_filter.PassageFilter(names, passage_filter.Similarity(**saved["similarity"]), saved["cutoff"])
    print("Fitting the passage filter from the completed annual corpus.", flush=True)
    keep = form_reports.fitted_filter(root, graph)
    save_json(path, {"identity": identity, "listed": sorted(keep.names.listed),
                     "first_public": sorted(keep.names.first_public.items()), "similarity": vars(keep.similarity),
                     "cutoff": keep.cutoff})
    return keep


def shadow_slots(entries: list[dict], count: int = SHADOW_FILINGS) -> set[str]:
    forms = defaultdict(list)
    for entry in entries:
        forms[entry["form"]].append(entry["slot"])
    return {slot for slots in forms.values()
            for slot in passage_filter.draw(slots, count, 20261215)}


def shadow_report(root: Path, entries: list[dict], keep: passage_filter.PassageFilter, model: str,
                  current: current_report_filter.CurrentReportFilter | None = None,
                  filtered_forms: frozenset[str] = frozenset()) -> dict:
    """Compare the filtered model read with a complete model read and the rules on the same sample."""
    counts, reads = defaultdict(Counter), defaultdict(list)
    cache = model_arm.cache_folder(root)
    for entry in entries:
        model_found, rule_found = set(), set()
        for passage in read_passages(root, entry):
            row = passage.row(entry["company"])
            answer = model_arm.answer(cache, model, row)
            if answer is None:
                raise ValueError(f"{entry['slot']}: shadow sample has an unanswered passage")
            candidates = answer[0]
            if passage.read_as == "table":
                intro, *table = passage.rows
                predicted = rules.extract_table(table, intro, entry["company"])
            else:
                predicted = rules.extract(passage.text, entry["company"], rules.fiscal_year_of(entry.get("report_date")))
            predicted, _ = llm_arm.checked([vars(c) for c in predicted], passage.text)
            model_found.update((c.counterparty.casefold(), c.role, c.status) for c in candidates)
            rule_found.update((c.counterparty.casefold(), c.role, c.status) for c in predicted)
            reads[entry["form"]].append(passage_filter.Read(
                (entry["slot"], form_reports.filing_day(entry)), passage.text,
                llm_arm.estimate_tokens(llm_arm.prompt_text(row)),
                tuple((c.counterparty, c.role, c.exposure or "") for c in candidates)))
        counts[entry["form"]].update(filings=1, model=len(model_found), rules=len(rule_found),
                                     overlap=len(model_found & rule_found))
    return {form: {"comparison": dict(count), "filter": (
        None if form in fetch_forms.CURRENT_REPORTS and form not in filtered_forms
        else passage_filter.measure(reads[form], current if form in filtered_forms else keep))}
        for form, count in sorted(counts.items())}


def annual_links(root: Path, entry: dict) -> dict:
    result = corpus_links.filing_links(root, entry)
    result["links"] = [link for link in result["links"] if link["source_check"]]
    return result


def build_links(root: Path, manifest: str, link_file: Path, process: Any, jobs: int) -> None:
    for attempt in range(3):
        try:
            corpus_links.run(root, manifest, link_file.name, process=process, jobs=jobs)
            return
        except SystemExit as error:
            if "filing(s) timed out" not in str(error) or attempt == 2:
                raise


def verify_links(path: Path, client: Any, model: str, jobs: int, limit: int) -> Path:
    raw = path.read_bytes()
    checksum = hashlib.sha256(raw).hexdigest()
    slots = json.loads(raw)
    out = verify_corpus.verdicts_path(path, model)
    with stage_lock(out.parent, out.name):
        saved = load.read_verdicts(out, checksum) if out.exists() else None
        eligible = saved.get("graph_eligible_only", False) if saved is not None else True
        original = verify_corpus.work(slots, graph_eligible_only=eligible)
        if not out.exists():
            rows, claims, owners = original
            print(f"{path.name}: verifying {sum(map(len, claims.values())):,} claims with {jobs} workers.", flush=True)
            result = verify.verify(rows, claims, client, model, llm_arm.CACHE, verify.BATCH_SIZE, jobs,
                                   retry_transport=True)
            by_link = verify_corpus.verdicts_by_link(result["verdicts"], owners)
            counts = Counter(v["verdict"] for filing in by_link.values() for v in filing.values())
            save_json(out, {"prompt_version": verify.PROMPT_VERSION, "model": model,
                            "code_tag": arm_tags.tag("verify_corpus"), "links": path.name,
                            "links_sha256": checksum, "complete": True, "failed": result["failed"],
                            "counts": dict(sorted(counts.items())), "verdicts": by_link,
                            "graph_eligible_only": eligible})
            print(f"{path.name}: {result['claims']:,} claims, {result['failed']:,} unresolved after initial verification.",
                  flush=True)
        saved = load.read_verdicts(out, checksum)
        if saved["failed"] or out.with_suffix(".retry.jsonl").exists():
            verify_corpus.retry_failed(out, checksum, original, client, model, llm_arm.CACHE,
                                       verify.BATCH_SIZE, jobs)
        failed = load.read_verdicts(out, checksum)["failed"]
        if failed > limit:
            raise SystemExit(f"{failed:,} claims remain unresolved in {out.name}. Rerun to retry only those claims.")
        print(f"{path.name}: {failed:,} unresolved claims excluded from the checked graph.", flush=True)
    return out


def validate_6k(root: Path, entries: list[dict], current: current_report_filter.CurrentReportFilter,
                 client: RetryClient, model: str, args: argparse.Namespace) -> tuple[bool, set[str]]:
    """Check a small full-read sample from each new foreign filer before filtering its current reports."""
    per_filer = defaultdict(list)
    for entry in entries:
        if entry["form"] == "6-K":
            per_filer[entry["anchor"]].append(entry["slot"])
    shadow = {slot for slots in per_filer.values() for slot in passage_filter.draw(slots, 5, 20261220)}
    if not shadow:
        return False, shadow
    sample = [entry for entry in entries if entry["slot"] in shadow]
    name = "wave1_pilot_6k_validation"
    report_path = root / f"{name}.json"
    manifest_path = root / f"{name}_manifest.json"
    link_path = root / f"{name}_links.json"
    verdict_path = verify_corpus.verdicts_path(link_path, model)
    sample_identity = {"slots": sorted(shadow), "filter": current_report_filter.identity(
        json.loads((root / "wave1_pilot_current_filter.json").read_text()))}
    if report_path.exists():
        report = json.loads(report_path.read_text())
        if report.get("identity") != sample_identity:
            raise SystemExit("The saved 6-K validation belongs to another sample or filter.")
        if (link_path.exists() and verdict_path.exists() and report.get("links_sha256") == digest(link_path)
                and report.get("verdicts_sha256") == digest(verdict_path)):
            return report["accepted"], shadow
    print(f"Reading {len(sample)} full 6-Ks to validate the current-report filter on foreign issuers.", flush=True)
    if not manifest_path.exists():
        save_json(manifest_path, {"schema": 1, "slots": {entry["slot"]: entry for entry in sample}})
    if not link_path.exists() or link_path.with_name(link_path.name + ".partial.jsonl").exists():
        client.stage = "6-K sample extraction"
        extract_chunk(root, sample, current.baseline, shadow, client, model, args)
        build_links(root, manifest_path.name, link_path,
                    partial(form_links.form_links, only_verified_quotes=True), args.build_jobs)
    client.stage = "6-K sample verification"
    verdicts = verify_links(link_path, client, model, args.jobs, args.exclude_unresolved)
    report = current_report_filter.evaluate_new_form(root, sample, link_path, verdicts, current, args.scan_jobs)
    report["identity"] = sample_identity
    report["links_sha256"] = digest(link_path)
    report["verdicts_sha256"] = digest(verdicts)
    save_json(report_path, report)
    print(json.dumps(report, indent=1), flush=True)
    return report["accepted"], shadow


def fetch_group(root: Path, anchors: tuple[fetch_semis.Anchor, ...], forms: tuple[str, ...], manifest: str,
                years: tuple[int, int] | None = None) -> int:
    if forms == ("10-K",):
        return fetch_semis.fetch_all_years(root, anchors, manifest, years=years)
    return fetch_forms.fetch(root, anchors, forms, years or fetch_semis.all_years(), name=manifest)
