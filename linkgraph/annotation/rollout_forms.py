"""Extend the annual semiconductor graph with 8-Ks, then 10-Qs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path

from ..core.env import load_dotenv
from ..extract.llm_arm import JOBS
from ..extract.verify import PROMPT_VERSION
from ..store.load import read_verdicts
from .fetch_semis import ALL_MANIFEST_NAME, exclusive

ROOT = Path(__file__).resolve().parent
FORMS = (("8-K", "8k"), ("10-Q", "10q"))


def check_8k_links(manifest: Path, links: Path) -> str:
    """Check complete 8-K extraction and return the digest of the checked links file."""
    slots = json.loads(manifest.read_text(encoding="utf-8"))["slots"]
    raw = links.read_bytes()
    built = json.loads(raw)
    if not slots or built.keys() != slots.keys() or any(entry.get("status") != "ok" for entry in slots.values()):
        raise SystemExit("The 8-K links do not cover every filing in the manifest.")
    unanswered = sum(entry["model_extraction"]["unanswered"] for entry in built.values())
    if unanswered:
        raise SystemExit(f"The 8-K links still have {unanswered:,} unanswered passage occurrences. Finish extraction first.")
    return hashlib.sha256(raw).hexdigest()


def check_saved_8k_verdicts(path: Path, digest: str, model: str, limit: int) -> int:
    saved = read_verdicts(path, digest)
    if (saved.get("model"), saved.get("prompt_version")) != (model, PROMPT_VERSION):
        raise SystemExit("The saved 8-K verdicts use a different verifier model or prompt.")
    unresolved = sum(v["verdict"] == "failed" for filing in saved["verdicts"].values() for v in filing.values())
    if unresolved != saved["failed"]:
        raise SystemExit("The saved 8-K verdicts disagree with their unresolved count.")
    if unresolved > limit:
        raise SystemExit(f"{unresolved} 8-K claims are unresolved. The exclusion limit is {limit}.")
    return unresolved


def rollout(root: Path, annual_links: str, annual_verdicts: Path, model: str, dry_run: bool, *, jobs: int = JOBS,
            resume_from_8k_links: bool = False, resume_from_8k_verification: bool = False,
            exclude_unresolved_8k: int | None = None) -> int:
    def run(module: str, *args: str) -> None:
        command = [sys.executable, "-m", f"linkgraph.{module}", *args]
        print(shlex.join(["python", *command[1:]]), flush=True)
        if not dry_run:
            subprocess.run(command, check=True)

    annual_check = json.loads(annual_verdicts.read_text(encoding="utf-8"))
    if model != annual_check["model"]:
        raise SystemExit(f"The annual verdicts use {annual_check['model']}; use the same model for this rollout.")
    if annual_check["prompt_version"] != PROMPT_VERSION:
        raise SystemExit(f"The annual verdicts use {annual_check['prompt_version']}; the local verifier uses {PROMPT_VERSION}.")
    if annual_check["links_sha256"] != hashlib.sha256((root / annual_links).read_bytes()).hexdigest():
        raise SystemExit("The annual verdicts belong to a different links file.")
    if not dry_run:
        load_dotenv()
        if "@" not in os.environ.get("SEC_USER_AGENT", ""):
            raise SystemExit("Set SEC_USER_AGENT in the launch environment before fetching filings.")

    manifests = [str(root / ALL_MANIFEST_NAME)]
    links = [str(root / annual_links)]
    verdicts = [str(annual_verdicts)]
    graph_folder = root / "graph"
    model_args = ("--model", model, "--jobs", str(jobs))
    for form, slug in FORMS:
        manifest = f"semis_{slug}_manifest.json"
        link_file = f"semis_{slug}_links.json"
        verdict_file = root / f"semis_{slug}_links.verdicts.{model}.{annual_check['prompt_version']}.json"
        scope = ("--root", str(root), "--manifest", manifest)
        exclusion_limit = exclude_unresolved_8k if form == "8-K" else None
        retry_verdicts = form == "8-K" and resume_from_8k_verification
        reuse_links = retry_verdicts or exclusion_limit is not None
        if not reuse_links and (form != "8-K" or not resume_from_8k_links):
            run("annotation.fetch_forms", *scope, "--forms", form)
            routing = ("--filtered", "--db", str(graph_folder / "semis_through_8k.sqlite")) if form == "10-Q" else ()
            run("extract.form_reports", *scope, *model_args, *routing)
        if not reuse_links:
            link_workers = ("--jobs", "4") if form == "8-K" else ()
            run("annotation.form_links", *scope, "--links", link_file, "--only-verified-quotes", *link_workers)
        if exclusion_limit is not None:
            digest = check_8k_links(root / manifest, root / link_file)
            unresolved = check_saved_8k_verdicts(verdict_file, digest, model, exclusion_limit)
            print(f"Using saved 8-K verdicts. The checked graph excludes {unresolved} unresolved claims.", flush=True)
        else:
            if not dry_run and form == "8-K":
                check_8k_links(root / manifest, root / link_file)
            retry_args = ("--retry-failed",) if retry_verdicts else ()
            run("annotation.verify_corpus", "--root", str(root), "--links", link_file, *model_args, *retry_args)
            if not dry_run:
                checked = json.loads(verdict_file.read_text(encoding="utf-8"))
                if checked["failed"]:
                    raise SystemExit(f"{checked['failed']} {form} claims await semantic verdicts. Rerun to resume from the cache.")
        manifests.append(str(root / manifest))
        links.append(str(root / link_file))
        verdicts.append(str(verdict_file))
        working_graph = graph_folder / f"semis_through_{slug}.sqlite"
        run("store.load", "--db", str(working_graph), "--replace", "--links", *links,
            "--manifest", *manifests, "--verdicts", *verdicts)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--annual-links", default="semis_all_2026_links.json")
    parser.add_argument("--annual-verdicts", type=Path, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--jobs", type=int, default=JOBS,
                        help="model requests in flight during extraction and verification (default: %(default)s)")
    resume = parser.add_mutually_exclusive_group()
    resume.add_argument("--resume-from-8k-links", action="store_true",
                        help="build links from the completed 8-K extraction and continue the rollout")
    resume.add_argument("--resume-from-8k-verification", action="store_true",
                        help="retry unresolved 8-K claims using saved links and verdicts, then continue the rollout")
    resume.add_argument("--exclude-unresolved-8k", type=int, metavar="MAX",
                        help="use saved 8-K links and verdicts, excluding up to MAX unresolved claims from the checked graph")
    parser.add_argument("--dry-run", action="store_true", help="print the staged commands without running them")
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error("--jobs must be at least 1")
    if args.exclude_unresolved_8k is not None and args.exclude_unresolved_8k < 0:
        parser.error("--exclude-unresolved-8k must be non-negative")
    root, annual_verdicts = (Path(os.path.relpath(p)) for p in (args.root, args.annual_verdicts))
    try:
        with nullcontext() if args.dry_run else exclusive(root, "forms_rollout"):
            return rollout(root, args.annual_links, annual_verdicts, args.model, args.dry_run, jobs=args.jobs,
                           resume_from_8k_links=args.resume_from_8k_links,
                           resume_from_8k_verification=args.resume_from_8k_verification,
                           exclude_unresolved_8k=args.exclude_unresolved_8k)
    except subprocess.CalledProcessError as exc:
        return exc.returncode


if __name__ == "__main__":
    sys.exit(main())
