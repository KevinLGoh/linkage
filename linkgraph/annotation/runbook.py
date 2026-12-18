"""The owner's Phase 1 commands as stages, each result checked before the next (FEASIBILITY.md, What the owner does next).

    python -m linkgraph.annotation.runbook sec [--accept-survey]     # needs SEC_USER_AGENT: fetch, pin reference lists and
                                                                      # XBRL labels, check patterns, extract, load, export
    python -m linkgraph.annotation.runbook resolve                    # needs SEC_USER_AGENT: fetch, successions, resolution sheet, graph
    python -m linkgraph.annotation.runbook models --model SPEC
    python -m linkgraph.annotation.runbook all --model SPEC [--dry-run]     # sec, resolve, models

The sec stage fetches the core anchors and a second anchor file: anchors/prototype.json, or the file given with
--anchors or LINKGRAPH_ANCHORS. With --corpus NAME (or LINKGRAPH_CORPUS) the anchor file is a corpus of its own, as for
another industry: no semiconductor anchor is fetched, and every stage reads and writes that corpus's files (corpora.py),
ending in graph/corpus_NAME.sqlite. Its models stage skips the arms on the semiconductor sheets and the resolution sheet,
which are semiconductor labelling work: it makes the production chain's runs, and the arms on the corpus's own sheet
(relations_sheet --draw-corpus) once that is in labels/.

Each command runs its module as a subprocess from the project root, so it behaves exactly as when typed by hand. The run
stops at the first command that exits non-zero or leaves an expected file missing, and says what to fix. --dry-run prints
every command and runs and checks nothing. A stage can be run again: the fetches resume from their manifests,
corpus_links from its partial file, the model runs from their caches, and the store is rebuilt with --replace.

The models stage runs the three arms on three sheets and compares them, then the production chain over the fetched
corpus: the XBRL member and EX-21 judgements, the ambiguous successions, model_arm's reading of every routed passage,
corpus_links again to read those answers, the resolver's judgements and its sheet, the semantic check on the all-years
links (verify_corpus), the business each counterparty names (name_entities), and the graph: sixteen model runs, nine of
the arms and seven in the chain. The successions question
fetches filings, so it is asked only with SEC_USER_AGENT. Once eval_sheets' relations_eval.csv and
relations_recall.csv are in labels/, the arms run on them too, so up to twenty-two model runs; the recall sheet holds whole
filings, some 4,500 rows in its dry run.

The all-years graph goes to graph/semis_all.sqlite and graph/semis_all_<cutoff>_semantic.gexf, beside the sampled corpus's graph.
Every build loads each complete verify_corpus run of the links as they are, and the name_entities run of the current
prompt on them, so each counterparty is named by its business. The view leaves out the links that run
denies, so it is written only with exactly one run; without one, the build warns and leaves any earlier view as it is."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..core.env import PROJECT_ROOT
from ..core.errors import LinkgraphError
from ..core.files import read_sheet
from ..llm.model import ModelConfigError, resolve
from .name_entities import QUESTION as NAMING
from . import corpora
from .fetch_semis import ALL_MANIFEST_NAME, PROTOTYPE_SURVEY_NAME, STUDY_START, all_years, load_anchors, survey_name

ANNOTATION = Path("linkgraph/annotation")
LABELS = ANNOTATION / "labels"
RUNS = LABELS / "runs"
GRAPH = ANNOTATION / "graph"
SURVEY = ANNOTATION / PROTOTYPE_SURVEY_NAME
ALL_LINKS = "semis_all_links.json"
LINKS = "semis_links.json"
SEC_NAMES = ANNOTATION / "sec_names" / "cik-lookup-data.txt"
DB = GRAPH / "semis_all.sqlite"
CUTOFF_STEP = 5
RESOLUTION = LABELS / "resolution_dev.csv"
# The fresh holdout runs before it is labelled: the arms read each row's text, never its labels, so their predictions
# stay unbiased and are scored once the labels are in.
SHEETS = (LABELS / "relations_dev.csv", LABELS / "relations_holdout.csv", LABELS / "relations_fresh.csv")
# The Gate 1 sheets eval_sheets draws, run the same way once they are in labels/ and skipped until then.
EVAL_SHEETS = (LABELS / "relations_eval.csv", LABELS / "relations_recall.csv")
REPORT = RUNS / "compare_arms.md"
STAGES = ("sec", "resolve", "models")

FETCH = "linkgraph.annotation.fetch_semis"
CORPUS = "linkgraph.annotation.corpus_links"
RESOLVE = "linkgraph.annotation.resolve_semis"
COMPARE = "linkgraph.annotation.compare_arms"
SCORE_RECALL = "linkgraph.annotation.score_recall"
HYBRID = "linkgraph.extract.hybrid"
LLM_ARM = "linkgraph.extract.llm_arm"
VERIFY = "linkgraph.extract.verify"
VERIFY_CORPUS = "linkgraph.annotation.verify_corpus"
LOAD = "linkgraph.store.load"
EXPORT = "linkgraph.store.export"
PATTERNS = "linkgraph.extract.pattern_speed"
LEGAL_FORMS = "linkgraph.reference.legal_forms"
PLACES = "linkgraph.reference.places"
XBRL_MEMBERS = "linkgraph.annotation.xbrl_members"
EX21_JUDGE = "linkgraph.extract.ex21_judge"
SUCCESSIONS = "linkgraph.annotation.successions"
MODEL_ARM = "linkgraph.extract.model_arm"
RESOLVE_JUDGE = "linkgraph.annotation.resolve_judge"
NAME_ENTITIES = "linkgraph.annotation.name_entities"
MATCH_JUDGE = "linkgraph.annotation.match_judge"
# The model runs of the production chain: XBRL members, EX-21, successions, model_arm, the
# resolver, verify_corpus, name_entities and match_judge.
CHAIN_RUNS = 8
# The warning prefixes of the model runs, whose answers are cached, so a partial one is finished by running again.
PAID = ("hybrid", "llm_arm", "verify", "xbrl_members:", "ex21_judge:", "successions:", "model_arm:", "resolve_judge:",
        "name_entities:", "match_judge:")

# A registrant whose first 10-K came more than seven years into the study period is either young or a newer registrant
# that took over the ticker; either way the owner looks before fetching it.
LATE_START = STUDY_START + 7
PREDICTIONS = re.compile(r"[Pp]redictions: (.+)$", re.MULTILINE)       # "Verified predictions:" from verify
FAILED = re.compile(r"\b(\d+) failed\b")
PARTIAL = re.compile(r"^Partial: .*$", re.MULTILINE)
UNUSABLE = re.compile(r"\b(\d+) (?:passage\(s\) )?without a usable (?:reply|answer)\b")
SLOW_PATTERN = re.compile(r"^.+: (?:did not finish in the timeout|\d+ times slower on text) .*$", re.MULTILINE)
PATTERNS_CHECKED = re.compile(r"^\d+ patterns checked; \d+ slow$", re.MULTILINE)

Runner = Callable[[list[str], Path], tuple[int, str]]


class Stopped(Exception):
    """A check failed; the message says what to fix."""


def run_subprocess(argv: list[str], cwd: Path) -> tuple[int, str]:
    """Run a command, echoing its output as it comes, and return its exit code and output (stderr included)."""
    lines = []
    with subprocess.Popen(argv, cwd=cwd, env={**os.environ, "PYTHONUNBUFFERED": "1"}, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            lines.append(line)
    return process.returncode, "".join(lines)


def survey_problems(row: dict) -> list[str]:
    if "error" in row:
        return [f"survey failed: {row['error']}"]
    problems = []
    if not row.get("name_matches"):
        problems.append("EDGAR name does not contain the expected name")
    if not row.get("html_ten_ks"):
        problems.append("no HTML 10-K")
    if row.get("first_year") is None or row["first_year"] > LATE_START:
        problems.append(f"short history: first 10-K in {row.get('first_year')}")
    return problems


def cutoffs(first_year: int, last_year: int) -> list[str]:
    """1 January of each year divisible by CUTOFF_STEP that has at least CUTOFF_STEP filing years before it and is no later
    than the year after the last filing: 2015, 2020 and 2025 for filings of 2009-2025."""
    return [f"{year}-01-01" for year in range(first_year + CUTOFF_STEP, last_year + 2) if year % CUTOFF_STEP == 0]


def filing_years(manifest: Path) -> tuple[int, int]:
    """The first and last filing years of the manifest's fetched filings, or all_years() before any are fetched (a dry
    run, or a stage run before sec)."""
    if not manifest.exists():
        return all_years()
    slots = json.loads(manifest.read_text(encoding="utf-8")).get("slots", {}).values()
    years = [int(entry["filing_date"][:4]) for entry in slots if entry.get("status") == "ok" and entry.get("filing_date")]
    return (min(years), max(years)) if years else all_years()


def partial_warnings(output: str) -> list[str]:
    """What a model run printed about work it did not finish: failed or unusable replies, or a partial check."""
    found = [f"{n} failed" for n in FAILED.findall(output) if int(n)]
    found += [f"{n} without a usable answer" for n in UNUSABLE.findall(output) if int(n)]
    return found + PARTIAL.findall(output)


def run_count(sheets: int) -> int:
    """How many model runs the models stage makes: three arms on each sheet, and the production chain."""
    return 3 * sheets + CHAIN_RUNS


@dataclass
class Runbook:
    root: Path = PROJECT_ROOT
    runner: Runner = run_subprocess
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    dry_run: bool = False
    accept_survey: bool = False
    model: str | None = None
    anchors: Path | None = None             # the anchor file fetched beside the core set; None for the prototype set
    corpus: corpora.Corpus | None = None    # with `anchors`, a corpus of its own in place of the semiconductor one
    ran: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    next_steps: list[str] = field(default_factory=list)

    def command(self, module: str, *args: object, outputs: tuple[Path, ...] = (), may_fail: bool = False,
                hint: str = "read its output above, fix the cause and run the stage again") -> str:
        """Run one module and return its output; stop on a non-zero exit (unless `may_fail`) or a missing output."""
        words = ["-m", module, *map(str, args)]
        shown = shlex.join(["python", *words])
        print(f"$ {shown}", flush=True)
        if self.dry_run:
            return ""
        code, output = self.runner([sys.executable, *words], self.root)
        if code and not may_fail:
            raise Stopped(f"`{shown}` exited {code}: {hint}")
        for path in outputs:
            if not (self.root / path).exists():
                raise Stopped(f"`{shown}` finished but {path} is missing")
        self.ran.append(shown)
        return output

    def require_user_agent(self, stage: str) -> None:
        if self.environ.get("SEC_USER_AGENT", "").strip():
            return
        message = (f"{stage} needs SEC_USER_AGENT, a name and contact email SEC asks for: "
                   'export SEC_USER_AGENT="Your Name you@example.com", or put that line in .env')
        if not self.dry_run:
            raise Stopped(message)
        print(f"(note: {message})")

    def _mtime(self, path: Path) -> int | None:
        target = self.root / path
        return target.stat().st_mtime_ns if target.exists() else None

    @property
    def survey(self) -> Path:
        if self.corpus:
            return ANNOTATION / self.corpus.survey
        return SURVEY if self.anchors is None else ANNOTATION / survey_name(self.anchors)

    @property
    def anchor_args(self) -> tuple[str, ...]:
        if self.corpus:
            return ("--anchors", str(self.anchors), "--corpus", self.corpus.name)
        return ("--set", "prototype") if self.anchors is None else ("--anchors", str(self.anchors))

    @property
    def manifest(self) -> str:
        return self.corpus.manifest if self.corpus else ALL_MANIFEST_NAME

    @property
    def links(self) -> str:
        return self.corpus.links if self.corpus else ALL_LINKS

    @property
    def db(self) -> Path:
        return ANNOTATION / self.corpus.db if self.corpus else DB

    def gexf(self, cutoff: str) -> Path:
        return ANNOTATION / self.corpus.gexf(cutoff) if self.corpus else GRAPH / f"semis_all_{cutoff}_semantic.gexf"

    @property
    def anchor_file(self) -> str:
        return str(ANNOTATION / "anchors" / "prototype.json") if self.anchors is None else str(self.anchors)

    def sec(self) -> None:
        self.require_user_agent("sec")
        before = self._mtime(self.survey)
        # The survey exits 1 when an anchor fails but still writes every row, and the rows say more than the exit code.
        self.command(FETCH, "--survey", *self.anchor_args, may_fail=True)
        if self.dry_run:
            print(f"  (then checks {self.survey}, and stops on a flagged row unless --accept-survey)")
        else:
            if self._mtime(self.survey) in (None, before):
                raise Stopped(f"the anchor survey did not write {self.survey}: read its output above")
            self.check_survey()
        if not self.corpus:
            self.command(FETCH, "--all-years")
        self.command(FETCH, "--all-years", *self.anchor_args,
                     hint="read the error above: an anchor whose EDGAR name does not contain its expected_name is refused "
                          f"(correct it in {self.anchor_file}), an anchor key may already belong to another CIK, another "
                          "fetch may be running, or the network failed; then run the stage again")
        if self.corpus:
            self.command(FETCH, "--verify", "--corpus", self.corpus.name)
        else:
            self.command(FETCH, "--verify", "--all-years")
            self.command(FETCH, "--verify")
        repin = ("read the error above: if the publisher changed the list, run the command again with --repin by hand, "
                 "knowing that what is read from it may change; then run the stage again")
        self.command(LEGAL_FORMS, hint=repin)
        self.command(PLACES, hint=repin)
        self.command(XBRL_MEMBERS, "--fetch", *self.manifest_args)
        self.check_patterns()
        self.read_links()
        self.build_graph()
        if self.corpus:
            self.next_steps.append(f"Open {self.gexf('*')} in Gephi, once written.")
        else:
            self.next_steps.append(f"Open {GRAPH}/semis_all_*_semantic.gexf in Gephi, once written. The prototype registrants, now fetched, are the "
                                   "source for a fresh holdout (FEASIBILITY.md, section 6).")

    @property
    def manifest_args(self) -> tuple[str, ...]:
        """The --manifest of the modules that read the semiconductor manifests unless told otherwise."""
        return ("--manifest", self.manifest) if self.corpus else ()

    def read_links(self) -> None:
        self.command(CORPUS, "--manifest", self.manifest, "--links", self.links, outputs=(ANNOTATION / self.links,))
        self.command(CORPUS, "--links", self.links, "--summary")

    def check_patterns(self) -> None:
        """Warn, never stop, on a slow extraction pattern before the corpus pass: slowness costs time, not correctness, and a
        known slow pattern stays while the rules are frozen. The pass itself skips a filing that runs over its limit."""
        output = self.command(PATTERNS, may_fail=True)
        if self.dry_run:
            return
        self.warnings += [f"pattern_speed: {line}" for line in SLOW_PATTERN.findall(output)]
        if not PATTERNS_CHECKED.search(output):
            self.warnings.append("pattern_speed: the check did not finish; read its output above")

    def check_survey(self) -> None:
        rows = json.loads((self.root / self.survey).read_text(encoding="utf-8"))
        flagged, failed = [], []
        print(f"\nAnchor survey ({self.survey}):")
        for row in rows:
            problems = survey_problems(row)
            if "error" in row:
                failed.append(row["key"])
                print(f"  {row['key']:18} {row['identifier']:10} {problems[0]}")
                continue
            print(f"  {row['key']:18} {row['cik']} {row['first_year']}-{row['last_year']} {row['ten_k_count']:3} 10-Ks "
                  f"{row['edgar_name']}" + (f"  <- {'; '.join(problems)}" if problems else ""))
            if problems:
                flagged.append(row["key"])
        if failed:
            raise Stopped(f"the survey could not read {', '.join(failed)}: see each row's error above. Fix a wrong "
                          f"identifier in {self.anchor_file}, or SEC access, and run the stage again")
        if flagged and not self.accept_survey:
            raise Stopped(f"check {', '.join(flagged)} on EDGAR (marked above). Fix any wrong identifier or expected_name "
                          f"in {self.anchor_file}, or, if they are right, run the stage again with --accept-survey")
        if flagged:
            self.warnings.append(f"survey: accepted after checking: {', '.join(flagged)}")

    def resolve(self) -> None:
        self.require_user_agent("resolve")
        if self.corpus:
            if not self.dry_run and not (self.root / ANNOTATION / self.links).exists():
                raise Stopped(f"{ANNOTATION / self.links} is missing, and the names to look up come from it: run the sec stage")
            self.command(RESOLVE, "--fetch", "--links", self.links, outputs=(SEC_NAMES,))
        else:
            self.command(RESOLVE, "--fetch", outputs=(SEC_NAMES,))
        # From the submission histories the fetch saved; the models stage asks about the ambiguous ones.
        self.command(SUCCESSIONS)
        if not self.corpus:
            self.write_resolution_sheet()
        # The fetch saves the corpus registrants' name histories, which date the names the graph matches them under.
        if self.dry_run or (self.root / ANNOTATION / self.links).exists():
            self.build_graph()
        else:
            self.warnings.append(f"resolve: {ANNOTATION / self.links} is missing, so the graph was not rebuilt; run the sec stage")
        if self.corpus:
            return
        self.next_steps.append(f"Fill the verdict column of {RESOLUTION} (right, wrong, should_abstain or should_resolve), "
                               f"then run: python -m {RESOLVE} --score")

    def write_resolution_sheet(self) -> None:
        """Write the sheet afresh from what the fetch saved, unless anyone has judged it. resolve_semis refuses to overwrite
        a sheet, so an unjudged one, which holds nothing but what regeneration rebuilds, is moved aside first and put back
        if regeneration fails."""
        sheet = self.root / RESOLUTION
        if self.dry_run:
            self.command(RESOLVE, outputs=(RESOLUTION,))
            print(f"  (first moves aside a {RESOLUTION} with no verdicts or notes; leaves a judged one as it is)")
            return
        if not sheet.exists():
            self.command(RESOLVE, outputs=(RESOLUTION,))
            return
        old = read_sheet(sheet)
        if any((row.get("verdict") or "").strip() or (row.get("notes") or "").strip() for row in old):
            print(f"{RESOLUTION} already holds verdicts or notes; left as it is.")
            return
        aside = sheet.with_name(sheet.stem + ".unjudged" + sheet.suffix)
        sheet.replace(aside)
        try:
            self.command(RESOLVE, outputs=(RESOLUTION,))
        except BaseException:       # Ctrl-C included, so the sheet is never left moved aside
            aside.replace(sheet)
            raise
        new = read_sheet(sheet)
        aside.unlink()      # unjudged and generated, so nothing is lost; the committed copy is in git
        resolved = lambda rows: sum(1 for row in rows if (row.get("cik") or "").strip())
        changed = sum(a != b for a, b in zip(old, new)) + abs(len(old) - len(new))
        print(f"{RESOLUTION} written again: {len(old)} -> {len(new)} mention(s), {resolved(old)} -> {resolved(new)} resolved, "
              f"{changed} row(s) changed.")

    def verdicts(self) -> list[Path]:
        """The complete verify_corpus runs on the links file as it is now, found by name and checked by content, so a
        rebuilt graph keeps every semantic check that still applies and never one of other links."""
        links = self.root / ANNOTATION / self.links
        if not links.exists():
            return []
        digest = hashlib.sha256(links.read_bytes()).hexdigest()
        found = []
        for path in sorted(links.parent.glob(f"{links.stem}.verdicts.*.json")):
            run = json.loads(path.read_text(encoding="utf-8"))
            if run.get("links_sha256") == digest and run.get("complete"):
                found.append(path.relative_to(self.root))
        return found

    def entities(self) -> list[Path]:
        """The name_entities runs of the current prompt on the links file as it is now, found by name and checked by
        content, so the graph never takes names given to other links or under an older prompt."""
        links = self.root / ANNOTATION / self.links
        if not links.exists():
            return []
        digest = hashlib.sha256(links.read_bytes()).hexdigest()
        found = []
        for path in sorted(links.parent.glob(f"{links.stem}.entities.*.{NAMING.version}.json")):
            if json.loads(path.read_text(encoding="utf-8")).get("links_sha256") == digest:
                found.append(path.relative_to(self.root))
        return found

    def build_graph(self) -> None:
        verdicts, entities = self.verdicts(), self.entities()
        if len(entities) > 1:
            self.warnings.append(f"graph: {len(entities)} name_entities runs on {self.links}, one per model, so none was "
                                 "loaded; remove all but the one to use")
        self.command(LOAD, "--db", self.db, "--links", ANNOTATION / self.links, "--manifest", ANNOTATION / self.manifest,
                     "--replace", *(["--verdicts", *verdicts] if verdicts else []),
                     *(["--entities", entities[0]] if len(entities) == 1 else []), outputs=(self.db,))
        # A dry run prints the whole chain, and by its last build verify_corpus has judged the links.
        if len(verdicts) == 1 or self.dry_run:
            for cutoff in cutoffs(*filing_years(self.root / ANNOTATION / self.manifest)):
                out = self.gexf(cutoff)
                self.command(EXPORT, "--db", self.db, "--cutoff", cutoff, "--out", out, outputs=(out,))
        elif verdicts:
            self.next_steps.append(f"{self.db} holds {len(verdicts)} semantic check runs, so no view was written; export one with "
                                   "--semantic MODEL@PROMPT.")
        else:
            self.warnings.append(f"graph: no complete semantic check of {self.links}, so no view was written; run the models stage")

    @property
    def asked(self) -> list[str]:
        return ["--model", str(self.model)]

    def models(self) -> None:
        if self.corpus:
            sheet = LABELS / f"relations_{self.corpus.stem}.csv"
            labelled = (self.root / sheet).exists()
            print(f"(models: corpus {self.corpus.name}, so {run_count(1) if labelled else CHAIN_RUNS} model runs: the "
                  f"production chain{f', and the arms on {sheet.name}' if labelled else ' only'})", flush=True)
            if labelled:
                self.model_run(HYBRID, sheet, *self.asked)
                self.model_run(LLM_ARM, sheet, *self.asked)
                self.model_run(VERIFY, sheet, "--rules", *self.asked)
                self.command(COMPARE, "--out", REPORT, outputs=(REPORT,))
                self.next_steps.append(f"Read {sheet.stem} in {REPORT} once the sheet is labelled.")
            else:
                self.next_steps.append(f"To measure extraction on this corpus, draw a sheet with python -m "
                                       f"linkgraph.annotation.relations_sheet --draw-corpus {self.corpus.name}, label it, "
                                       "and run models again.")
            if self.dry_run or (self.root / ANNOTATION / self.manifest).exists():
                self.production()
            else:
                self.warnings.append(f"models: {ANNOTATION / self.manifest} is missing, so the corpus was not read by the "
                                     "model nor the graph rebuilt; run the sec stage")
            if any(w.startswith(PAID) for w in self.warnings):
                self.next_steps.append("Some model runs were partial: run models again. Answers already given are cached.")
            return
        sheets = [*SHEETS, *(sheet for sheet in EVAL_SHEETS if (self.root / sheet).exists())]
        included = f", {', '.join(s.stem for s in sheets[len(SHEETS):])} included" if len(sheets) > len(SHEETS) else ""
        print(f"(models: {len(sheets)} sheets{included}, so up to {run_count(len(sheets))} model runs, the production "
              "chain included)", flush=True)
        for sheet in sheets:
            self.model_run(HYBRID, sheet, *self.asked)
            self.model_run(LLM_ARM, sheet, *self.asked)
            self.model_run(VERIFY, sheet, "--rules", *self.asked)
        self.command(COMPARE, "--out", REPORT, outputs=(REPORT,))
        if self.dry_run or (self.root / ANNOTATION / ALL_MANIFEST_NAME).exists():
            self.production()
        else:
            self.warnings.append(f"models: {ANNOTATION / ALL_MANIFEST_NAME} is missing, so the corpus was not read by the "
                                 "model nor the graph rebuilt; run the sec stage")
        self.next_steps.append(f"Read {REPORT}: the plain LLM arm is the only unbiased one on the used holdout.")
        if EVAL_SHEETS[1] in sheets:
            self.next_steps.append(f"Once {EVAL_SHEETS[1]} is labelled, its recall by filing: python -m {SCORE_RECALL}")
        if any(w.startswith(PAID) for w in self.warnings):
            self.next_steps.append("Some model runs were partial: run models again. Answers already given "
                                   "are cached.")

    def production(self) -> None:
        """The judgements and the model's reading that corpus_links reads from cache, then the links read again, the
        resolver's judgements, the semantic check and the graph. Each answer is cached, so a rerun asks only for new ones."""
        self.paid_run(XBRL_MEMBERS, "--judge", *self.manifest_args, *self.asked)
        self.paid_run(EX21_JUDGE, *self.asked)
        self.ask_successions()
        self.paid_run(MODEL_ARM, *self.manifest_args, *self.asked)
        if not self.corpus:
            self.command(CORPUS, outputs=(ANNOTATION / LINKS,))
        self.read_links()
        if self.corpus:
            pass    # resolve_judge and the resolution sheet are the semiconductor resolver's labelling work
        elif self.dry_run or (self.root / SEC_NAMES).exists():
            # resolve_judge asks about the mentions of the links just written; the sheet then reads its answers.
            self.paid_run(RESOLVE_JUDGE, *self.asked)
            self.write_resolution_sheet()
        else:
            self.warnings.append(f"models: {SEC_NAMES} is missing, so the resolver's judgements were not asked; run the "
                                 "resolve stage, then models again")
        self.paid_run(VERIFY_CORPUS, "--links", self.links, *self.asked,
                      hint=f"if it says the links file saved no passages, extract them again with `python -m "
                           f"{CORPUS} --manifest {self.manifest} --links {self.links}` and run models again")
        self.paid_run(NAME_ENTITIES, "--links", self.links, *self.asked)
        self.build_graph()
        # Last, as it asks about the built graph's nodes; the viewer and the research code read its answers.
        if self.dry_run or (self.root / SEC_NAMES).exists():
            self.paid_run(MATCH_JUDGE, "--db", self.db, *self.asked)

    def ask_successions(self) -> None:
        """successions fetches each ambiguous filing's text, so it asks only with SEC_USER_AGENT; otherwise
        the ambiguous successions stay undecided, as the resolve stage wrote them."""
        if not self.environ.get("SEC_USER_AGENT", "").strip():
            self.warnings.append("successions not asked: fetching their filings needs SEC_USER_AGENT; "
                                 "ambiguous successions stay undecided")
            if not self.dry_run:
                return
        self.paid_run(SUCCESSIONS, *self.asked,
                      hint="if it says no histories are saved, run the resolve stage first; then run models again")

    def paid_run(self, module: str, *args: object, hint: str = "read its output above, fix the cause and run the stage again") -> None:
        output = self.command(module, *args, hint=hint)
        self.warnings += [f"{module.rpartition('.')[2]}: {w}" for w in partial_warnings(output)]

    def model_run(self, module: str, sheet: Path, *args: object) -> None:
        """Each arm prints the file it wrote, whose name carries the model and the code version (extract/arm_tags.py)."""
        output = self.command(module, sheet, *args)
        if self.dry_run:
            return
        name = module.rpartition(".")[2]
        printed = PREDICTIONS.search(output)
        if not printed:
            raise Stopped(f"{name} on {sheet.stem} printed no predictions path: read its output above")
        path = Path(printed.group(1).strip())
        if not (self.root / path).exists():
            raise Stopped(f"{name} on {sheet.stem} finished but {path} is missing")
        self.warnings += [f"{name} on {sheet.stem}: {w}" for w in partial_warnings(output)]


def main(argv: list[str] | None = None, runner: Runner = run_subprocess, environ: Mapping[str, str] | None = None,
         root: Path = PROJECT_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("stage", nargs="+", choices=(*STAGES, "all"))
    parser.add_argument("--dry-run", action="store_true", help="print the commands; run and check nothing")
    parser.add_argument("--accept-survey", action="store_true", help="go on past flagged survey rows, once checked by hand")
    parser.add_argument("--model", help="SPEC for the model arms, such as openrouter:<model id>")
    parser.add_argument("--anchors", type=Path, metavar="FILE",
                        help="anchor file the sec stage fetches beside the core set, in place of anchors/prototype.json "
                             "(default: LINKGRAPH_ANCHORS, else the prototype set)")
    parser.add_argument("--corpus", metavar="NAME",
                        help="make the --anchors file a corpus of its own, with no semiconductor anchors, written to "
                             "corpus_NAME_* files and graph/corpus_NAME.sqlite (default: LINKGRAPH_CORPUS)")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    anchors = args.anchors or (Path(environ["LINKGRAPH_ANCHORS"]) if environ.get("LINKGRAPH_ANCHORS") else None)
    corpus = None
    if name := args.corpus or environ.get("LINKGRAPH_CORPUS"):
        if anchors is None:
            parser.error("--corpus needs its anchor file, given with --anchors or LINKGRAPH_ANCHORS")
        try:
            corpus = corpora.corpus(name)
        except ValueError as exc:
            parser.error(str(exc))
    if anchors is not None:
        anchors = anchors if anchors.is_absolute() else root / anchors
        try:
            load_anchors(anchors)
        except LinkgraphError as exc:
            parser.error(str(exc))
    stages = list(dict.fromkeys(s for given in args.stage for s in (STAGES if given == "all" else (given,))))
    if "models" in stages:
        if not args.model:
            parser.error("models needs --model SPEC")
        try:
            resolve(args.model)
        except ModelConfigError as exc:
            parser.error(str(exc))
    book = Runbook(root=root, runner=runner, environ=environ, dry_run=args.dry_run, accept_survey=args.accept_survey,
                   model=args.model, anchors=anchors, corpus=corpus)
    if args.dry_run:
        print(f"Dry run: nothing runs. python is {sys.executable}, run from {root}.")
        return run_stages(book, stages, args.dry_run)
    lock = root / "linkgraph" / "annotation" / ".runbook.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        handle = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        print(f"Another runbook is running ({lock} exists). Wait for it to finish. If none is running, delete that file and run again.")
        return 1
    os.write(handle, f"{os.getpid()}\n".encode())
    os.close(handle)
    try:
        return run_stages(book, stages, args.dry_run)
    finally:
        lock.unlink(missing_ok=True)


def run_stages(book: "Runbook", stages: list[str], dry_run: bool) -> int:
    for index, stage in enumerate(stages):
        print(f"\n== {stage} ==", flush=True)
        try:
            getattr(book, stage)()
        except Stopped as stop:
            print(f"\nSTOPPED in {stage}: {stop}")
            print(f"{len(book.ran)} command(s) finished before it. Not run: {', '.join(stages[index + 1:]) or 'nothing'}.")
            summary(book)
            return 1
    print("\n== summary ==")
    print(f"{len(book.ran)} command(s) ran." if not dry_run else "Dry run: no command ran.")
    summary(book)
    return 0


def summary(book: Runbook) -> None:
    for warning in book.warnings:
        print(f"warning: {warning}")
    if book.next_steps:
        print("Next:")
        for step in book.next_steps:
            print(f"- {step}")


if __name__ == "__main__":
    sys.exit(main())
