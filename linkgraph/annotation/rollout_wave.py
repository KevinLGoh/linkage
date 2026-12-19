"""Fetch and check the first wave of registrants named in the checked semiconductor graph."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from ..checks import graph_checks
from ..core.env import load_dotenv
from ..extract import current_report_filter, llm_arm, model_arm, verify
from ..store import load
from . import fetch_semis, form_links, match_judge, verify_corpus, xbrl_members
from .wave_retries import RetryClient, TokenLedger, retry_stage
from .wave_roster import check_baseline, checked_mentions, manifest_slots, refresh_histories, select_wave
from .wave_stages import (SHADOW_FILINGS, annual_links, build_links, digest, extract_chunk, fetch_group, load_filter,
                          save_json, shadow_report, shadow_slots, stage_lock, validate_6k, verify_links)

ROOT = Path(__file__).resolve().parent
BASE_MANIFESTS = ("semis_all_manifest.json", "semis_8k_manifest.json", "semis_10q_manifest.json")
BASE_LINKS = ("semis_all_2026_links.json", "semis_8k_links.json", "semis_10q_links.json")
GROUPS = (("annual", ("10-K",)), ("foreign", ("20-F", "40-F")),
          ("current", ("8-K", "6-K")), ("quarterly", ("10-Q",)))
CHUNK_FILINGS = 100
PILOT_SHADOW_FILINGS = 5
PILOT_FILER_COUNT = 10
PILOT_YEARS = (2021, 2025)


@contextmanager
def wave_lock(root: Path):
    """An interrupted runner releases the operating system lock automatically."""
    with (root / ".wave1_rollout.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A wave 1 rollout is already running.") from None
        yield


def rollout(args: argparse.Namespace) -> int:
    root, graph = args.root, args.graph
    scope = "wave1_pilot" if args.pilot else "wave1"
    years = PILOT_YEARS if args.pilot else None
    base = manifest_slots(root, BASE_MANIFESTS)
    filers = {slot: entry["cik"] for slot, entry in base.items() if entry.get("status") == "ok"}
    if not graph.is_file():
        raise SystemExit(f"Finish building the checked baseline graph first: {graph}")
    base_links = [root / name for name in BASE_LINKS]
    base_verdicts = [verify_corpus.verdicts_path(path, args.model) for path in base_links]
    checksums = [digest(path) for path in base_links]
    for checksum, verdict in zip(checksums, base_verdicts):
        load.read_verdicts(verdict, checksum)
    check_baseline(graph, filers, checksums, [digest(path) for path in base_verdicts], args.model)
    if args.list:
        mentions, owners = checked_mentions(graph, filers, args.model)
        ranked = select_wave(graph, mentions, owners, set(filers.values()))
        print(json.dumps(ranked[:PILOT_FILER_COUNT] if args.pilot else ranked, indent=1))
        return 0

    load_dotenv()
    if "@" not in os.environ.get("SEC_USER_AGENT", ""):
        raise SystemExit("Set SEC_USER_AGENT in the launch environment before fetching filings.")
    client, model, _ = llm_arm.client_for(args.model)
    if model != args.model or model_arm.extracting_model(root) != model:
        raise SystemExit("Use the model recorded by the existing extraction cache and checked graph.")
    state_path = root / f"{scope}_rollout.json"
    identity = {"graph": digest(graph), "model": args.model, "extraction": model_arm.PROMPT_VERSION,
                "verification": verify.PROMPT_VERSION, "version": 1}
    baseline_identity = dict(identity)
    if args.pilot:
        identity["pilot"] = {"filers": PILOT_FILER_COUNT, "years": list(PILOT_YEARS)}
    state = json.loads(state_path.read_text()) if state_path.exists() else {"identity": identity, "groups": {}}
    if state["identity"] != identity:
        raise SystemExit("The saved wave belongs to a different baseline graph, model or prompt.")
    current_path = root / "wave1_pilot_current_filter.json"
    baseline_path = root / "wave1_pilot_filter.json"
    if args.pilot and state["groups"].get("annual", {}).get("shadow_report"):
        if not current_path.exists() or not json.loads(current_path.read_text()).get("accepted"):
            raise SystemExit("Complete and pass the offline current-report filter evaluation before continuing the pilot.")
        current_report_filter.approved_filter(current_report_filter.baseline_from_file(baseline_path),
                                               baseline_path, json.loads(current_path.read_text()))

    def checkpoint() -> None:
        save_json(state_path, state)

    ledger = TokenLedger(root / f"{scope}_tokens.jsonl")
    retrying = RetryClient(client, ledger)
    if "roster" not in state:
        full_state_path = root / "wave1_rollout.json"
        full = json.loads(full_state_path.read_text()) if args.pilot and full_state_path.exists() else {}
        if full.get("identity") == baseline_identity and "roster" in full:
            ranked, missing = full["roster"], full.get("unavailable_histories", [])
        else:
            mentions, owners = checked_mentions(graph, filers, args.model)
            missing = refresh_histories(mentions)
            if missing:
                print(f"{len(missing)} SEC histories remain unavailable after retries; unresolved candidates are omitted.",
                      flush=True)
            # Asked before the roster is chosen, so a name matched to the wrong registrant never has its filings read.
            retrying.stage = "registrant matches"
            print(match_judge.summary(match_judge.ask_graph(graph, retrying, model)), flush=True)
            ranked = select_wave(graph, mentions, owners, set(filers.values()))
        state["unavailable_histories"] = missing
        state["candidate_count"] = len(ranked)
        state["roster"] = ranked[:PILOT_FILER_COUNT] if args.pilot else ranked
        checkpoint()
    anchors = tuple(fetch_semis.Anchor(**{k: row[k] for k in ("key", "role", "cik", "expected_name")})
                    for row in state["roster"])
    print(f"{scope}: {len(anchors):,} new registrants"
          f"{f' ({years[0]}–{years[1]})' if years else ''}.", flush=True)
    if not anchors:
        return 0

    def report_usage() -> None:
        report = ledger.report()
        save_json(root / f"{scope}_usage.json", report)
        print(f"{report['input_tokens']:,} input tokens; {report['total'].get('output', 0):,} output tokens "
              f"reported by the provider for {scope}.", flush=True)
    keep = None
    rank = {anchor.key: n for n, anchor in enumerate(anchors)}
    manifests = [root / name for name in BASE_MANIFESTS]
    links, verdicts = list(base_links), list(base_verdicts)
    for group, forms in GROUPS:
        progress = state["groups"].setdefault(group, {})
        # The corpus manifests also date registrants' annual-report lifetimes in the store.
        prefix = f"corpus_{scope}" if group in ("annual", "foreign") else scope
        manifest = f"{prefix}_{group}_manifest.json"
        link_file = root / f"corpus_{scope}_{group}_links.json"
        if not progress.get("fetched"):
            with stage_lock(root, manifest):
                for number, anchor in enumerate(anchors, 1):
                    if number <= progress.get("fetched_anchors", 0):
                        continue
                    print(f"{group}: fetching registrant {number}/{len(anchors)} ({anchor.expected_name}).", flush=True)
                    retry_stage(lambda: fetch_group(root, (anchor,), forms, manifest, years), f"{group} {anchor.key} filing fetch")
                    progress["fetched_anchors"] = number
                    checkpoint()
            if not (root / manifest).exists():
                save_json(root / manifest, fetch_semis._load_manifest(root, manifest))
            progress["fetched"] = True
            checkpoint()
        if not (root / manifest).is_file():
            raise SystemExit(f"The saved rollout is missing {manifest}.")
        entries = sorted(fetch_semis._load_manifest(root, manifest)["slots"].values(),
                         key=lambda e: (rank[e["anchor"]], e["slot"]))
        if any(entry.get("status") != "ok" for entry in entries):
            raise SystemExit(f"{manifest} has unsuccessful filings.")
        if not entries:
            continue
        if years and any(not years[0] <= int(e["filing_date"][:4]) <= years[1] for e in entries):
            raise SystemExit(f"{manifest} contains filings outside the pilot period.")
        print(f"{group}: {len(entries):,} filings in scope.", flush=True)
        if group == "annual" and not progress.get("xbrl"):
            if xbrl_members.judged_model(root) not in (None, model):
                raise SystemExit("The existing XBRL member cache uses another model.")
            with stage_lock(root, manifest):
                retry_stage(lambda: xbrl_members.fetch(root, [manifest]), "XBRL label fetch")
            names = xbrl_members.corpus_member_names(root, [manifest])
            retrying.stage = f"{group} XBRL"
            for _ in range(3):
                asked = xbrl_members.judge_members(names, root, retrying, model)
                if all(answer is not None for answer in asked.answers.values()):
                    break
            else:
                raise SystemExit("Some XBRL labels still await judgement. Rerun to resume.")
            progress["xbrl"] = True
            checkpoint()
        checksum = digest(root / manifest)
        if progress.setdefault("manifest_sha256", checksum) != checksum:
            raise SystemExit(f"{manifest} changed during the saved rollout.")
        checkpoint()
        shadow = shadow_slots(entries, PILOT_SHADOW_FILINGS if args.pilot else SHADOW_FILINGS)
        current = None
        filtered_forms = frozenset()
        if args.pilot and group == "current":
            if keep is None:
                keep = load_filter(root, graph, identity, scope)
            if not current_path.exists():
                raise SystemExit("Run the offline current-report filter evaluation before extracting current reports.")
            evaluated = json.loads(current_path.read_text())
            current = current_report_filter.approved_filter(keep, baseline_path, evaluated)
            filtered_forms = frozenset({"8-K"})
            if any(entry["form"] == "6-K" for entry in entries) and not args.read_6k_whole:
                accepted, foreign_shadow = validate_6k(root, entries, current, retrying, model, args)
                shadow.update(foreign_shadow)
                if not accepted:
                    raise SystemExit("The 6-K sample did not validate the filter. Review its report before choosing to read the remaining 6-Ks whole.")
                filtered_forms = filtered_forms | {"6-K"}
            filter_identity = current_report_filter.identity(evaluated)
            if (progress.get("chunks", 0) and "filtered_forms" in progress
                    and (progress["filtered_forms"] != sorted(filtered_forms)
                         or progress.get("current_filter") != filter_identity)):
                raise SystemExit("The current-report filter scope differs from the saved extraction checkpoint.")
            progress["filtered_forms"] = sorted(filtered_forms)
            progress["current_filter"] = filter_identity
            checkpoint()
        chunks = [entries[i:i + CHUNK_FILINGS] for i in range(0, len(entries), CHUNK_FILINGS)]
        shadow_path = root / f"{scope}_{group}_shadow.json"
        if progress.get("chunks", 0) < len(chunks) or not progress.get("shadow_report") or not shadow_path.is_file():
            if keep is None:
                keep = load_filter(root, graph, identity, scope)
            retrying.stage = f"{group} extraction"
            for number, chunk in enumerate(chunks, 1):
                if number <= progress.get("chunks", 0):
                    continue
                print(f"{group}: extraction chunk {number}/{len(chunks)} ({len(chunk)} filings).", flush=True)
                extract_chunk(root, chunk, keep, shadow, retrying, model, args, current, filtered_forms)
                progress["chunks"] = number
                checkpoint()
            report = shadow_report(root, [entry for entry in entries if entry["slot"] in shadow], keep, model,
                                   current, filtered_forms)
            save_json(shadow_path, report)
            progress["shadow_report"] = True
            checkpoint()
        partial_file = link_file.with_name(link_file.name + ".partial.jsonl")
        if not link_file.exists() or partial_file.exists():
            process = annual_links if group == "annual" else partial(form_links.form_links, only_verified_quotes=True)
            build_links(root, manifest, link_file, process, args.build_jobs)
        if set(json.loads(link_file.read_text())) != {entry["slot"] for entry in entries}:
            raise SystemExit(f"{link_file.name} does not cover its manifest.")
        retrying.stage = f"{group} verification"
        try:
            verdict = verify_links(link_file, retrying, model, args.jobs, args.exclude_unresolved)
        finally:
            report_usage()
        manifests.append(root / manifest)
        links.append(link_file)
        verdicts.append(verdict)
    output = root / "graph" / f"semis_through_{scope}.sqlite"
    graph_inputs = {path.name: digest(path) for path in (*manifests, *links, *verdicts)}
    if state.get("graph_inputs") != graph_inputs or not output.is_file():
        result = load.main(["--db", str(output), "--replace", "--links", *map(str, links),
                            "--manifest", *map(str, manifests), "--verdicts", *map(str, verdicts)])
        if result:
            return result
        state["graph_inputs"] = graph_inputs
        state.pop("graph_checked", None)
        checkpoint()
    report = root / f"{scope}_graph_checks.json"
    if not state.get("graph_checked") or not report.is_file():
        result = graph_checks.main(["--db", str(output), "--out", str(report)])
        if result:
            return result
        state["graph_checked"] = True
        checkpoint()
    report_usage()
    print(f"Checked graph: {output}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--graph", type=Path, default=ROOT / "graph" / "semis_through_10q.sqlite")
    parser.add_argument("--model", required=True)
    parser.add_argument("--pilot", action="store_true",
                        help="only the ten highest-ranked new registrants, filings from 2021 to 2025")
    parser.add_argument("--read-6k-whole", action="store_true",
                        help="in the pilot, read all 6-K passages instead of using the 6-K sample filter validation")
    parser.add_argument("--list", action="store_true", help="list candidates from saved SEC histories without fetching")
    parser.add_argument("--scan-jobs", type=int, default=4)
    parser.add_argument("--extract-jobs", type=int, default=2)
    parser.add_argument("--build-jobs", type=int, default=4)
    parser.add_argument("--jobs", type=int, default=8, help="semantic verification workers")
    parser.add_argument("--exclude-unresolved", type=int, default=0, metavar="MAX",
                        help="allow up to MAX unresolved claims per filing group after retries")
    args = parser.parse_args()
    if args.root.resolve() != ROOT:
        parser.error("use the annotation root shared by the entity resolver and model caches")
    args.root = Path(os.path.relpath(args.root.resolve()))
    args.graph = Path(os.path.relpath(args.graph.resolve()))
    if min(args.scan_jobs, args.extract_jobs, args.build_jobs, args.jobs) < 1 or args.exclude_unresolved < 0:
        parser.error("worker counts must be positive and the unresolved limit non-negative")
    if args.list:
        return rollout(args)
    with wave_lock(args.root):
        return rollout(args)


if __name__ == "__main__":
    sys.exit(main())
