"""The owner's runbook, with every command stood in for by a fake runner in a temporary project root. Offline."""

import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import corpora, runbook
from linkgraph.annotation.fetch_semis import survey_name
from linkgraph.annotation.runbook import (COMPARE, CORPUS, EX21_JUDGE, EXPORT, FETCH, HYBRID, LEGAL_FORMS, LLM_ARM, LOAD,
                                          MATCH_JUDGE, MODEL_ARM, PATTERNS, PLACES, RESOLVE, RESOLVE_JUDGE, LATE_START, RESOLUTION, RUNS,
                                          SUCCESSIONS, SURVEY, VERIFY, VERIFY_CORPUS, XBRL_MEMBERS, NAME_ENTITIES, run_count, cutoffs,
                                          filing_years, partial_warnings, survey_problems)

AGENT = {"SEC_USER_AGENT": "Test Runner test@example.com"}
MODEL = ["--model", "openrouter:test/model"]
ROW = {"key": "lattice", "role": "designer", "identifier": "LSCC", "cik": "0000855658", "edgar_name": "LATTICE SEMICONDUCTOR CORP",
       "name_matches": True, "ten_k_count": 30, "first_year": 1995, "last_year": 2025, "html_ten_ks": 25, "foreign_forms": []}
GRAPH = [LOAD]            # no view until the links have a semantic check
VIEWS = [EXPORT] * 3
SEC = [FETCH] * 5 + [LEGAL_FORMS, PLACES, XBRL_MEMBERS, PATTERNS] + [CORPUS] * 2 + GRAPH
RESOLVE_STAGE = [RESOLVE, SUCCESSIONS, RESOLVE] + GRAPH
ARMS = [HYBRID, LLM_ARM, VERIFY] * 3 + [COMPARE]
CHAIN = [XBRL_MEMBERS, EX21_JUDGE, SUCCESSIONS, MODEL_ARM] + [CORPUS] * 3 + [RESOLVE_JUDGE, RESOLVE, VERIFY_CORPUS, NAME_ENTITIES] + GRAPH + VIEWS + [MATCH_JUDGE]
ORDER = SEC + RESOLVE_STAGE + ARMS + CHAIN
# A corpus of its own fetches no core set and verifies one manifest, and leaves out the semiconductor labelling work.
CORPUS_SEC = [FETCH] * 3 + [LEGAL_FORMS, PLACES, XBRL_MEMBERS, PATTERNS] + [CORPUS] * 2 + GRAPH
CORPUS_RESOLVE = [RESOLVE, SUCCESSIONS] + GRAPH
CORPUS_CHAIN = [XBRL_MEMBERS, EX21_JUDGE, SUCCESSIONS, MODEL_ARM] + [CORPUS] * 2 + [VERIFY_CORPUS, NAME_ENTITIES] + GRAPH + VIEWS + [MATCH_JUDGE]
DRY_ORDER = SEC + VIEWS + RESOLVE_STAGE + VIEWS + ARMS + CHAIN


def flag(args, name):
    return args[args.index(name) + 1]


class FakeRunner:
    """Writes what each module would write and prints what it would print. `fail` names modules that exit 1, `silent` the
    ones that exit 0 without writing their file, and `printed` extra output per module."""

    def __init__(self, root, survey=(ROW,), fail=(), silent=(), printed=None, written=None):
        self.root, self.survey, self.fail, self.silent, self.printed = root, survey, set(fail), set(silent), printed or {}
        self.written = written or {}
        self.calls = []

    def write_verdicts(self, name="m", links_name=runbook.ALL_LINKS):
        links = self.root / runbook.ANNOTATION / links_name
        self.write(links.with_name(f"{links.stem}.verdicts.{name}.json"), json.dumps(
            {"links_sha256": hashlib.sha256(links.read_bytes()).hexdigest(), "complete": True}))

    def write_entities(self, name="m", version=None, links_name=runbook.ALL_LINKS):
        links = self.root / runbook.ANNOTATION / links_name
        return self.write(links.with_name(f"{links.stem}.entities.{name}.{version or runbook.NAMING.version}.json"),
                          json.dumps({"links_sha256": hashlib.sha256(links.read_bytes()).hexdigest(), "entities": {}}))

    def write(self, path, text="x"):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def __call__(self, argv, cwd):
        module, args = argv[2], argv[3:]
        self.calls.append((module, args))
        if module in self.fail:
            return 1, "Traceback: it broke\n"
        output = self.printed.get(module, "")
        if module == PATTERNS and module not in self.printed:
            output = "88 patterns checked; 0 slow\n"
        if module in self.silent:
            if module in (HYBRID, LLM_ARM):
                output += f"Predictions: {self.root / RUNS / 'never_written.json'}\n"
            return 0, output
        if module == FETCH and "--survey" in args and "--corpus" in args:
            self.write(runbook.ANNOTATION / corpora.corpus(flag(args, "--corpus")).survey, json.dumps(list(self.survey)))
        elif module == FETCH and "--survey" in args:
            survey = runbook.ANNOTATION / survey_name(Path(flag(args, "--anchors"))) if "--anchors" in args else SURVEY
            self.write(survey, json.dumps(list(self.survey)))
        elif module == FETCH and "--all-years" in args and "--corpus" in args:
            self.write(runbook.ANNOTATION / corpora.corpus(flag(args, "--corpus")).manifest, json.dumps({"slots": {}}))
        elif module == FETCH and args == ["--all-years"]:
            self.write(runbook.ANNOTATION / runbook.ALL_MANIFEST_NAME, json.dumps({"slots": {}}))
        elif module == CORPUS and "--summary" not in args:
            self.write(runbook.ANNOTATION / (flag(args, "--links") if "--links" in args else runbook.LINKS))
        elif module == VERIFY_CORPUS:
            self.write_verdicts(links_name=flag(args, "--links"))
        elif module == NAME_ENTITIES:
            self.write_entities(links_name=flag(args, "--links"))
        elif module == LOAD:
            self.write(flag(args, "--db"))
        elif module in (EXPORT, COMPARE):
            self.write(flag(args, "--out"))
        elif module == RESOLVE:
            if "--fetch" in args:
                self.write(runbook.SEC_NAMES)
            else:
                self.write(RESOLUTION, self.written.get(RESOLVE, "x"))
        elif module in (HYBRID, LLM_ARM):
            output += f"Predictions: {self.write(RUNS / Path(args[0]).stem / (module.rpartition('.')[2] + '.json'))}\n"
        elif module == VERIFY:
            output += f"Verified predictions: {self.write(RUNS / Path(args[0]).stem / 'rules_m_code-000000000000.verified.json')}\n"
        return 0, output

    def modules(self):
        return [module for module, _ in self.calls]


class RunbookTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # No manifest is written here, so the views fall back to the study window; pin it so ORDER holds in any year.
        patch = mock.patch.object(runbook, "all_years", return_value=(2009, 2025))
        patch.start()
        self.addCleanup(patch.stop)

    def run_book(self, argv, runner, environ=AGENT):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = runbook.main(argv, runner=runner, environ=environ, root=self.root)
        return code, out.getvalue()

    def test_dry_run_lists_every_command_in_order_and_runs_none(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["all", *MODEL, "--dry-run"], fake, environ={})
        self.assertEqual(code, 0)
        self.assertEqual(fake.calls, [])
        commands = [line[2:].split() for line in out.splitlines() if line.startswith("$ ")]
        self.assertEqual([c[2] for c in commands], DRY_ORDER)
        self.assertEqual(commands[0][3:], ["--survey", "--set", "prototype"])
        self.assertEqual(commands[DRY_ORDER.index(XBRL_MEMBERS)][3:], ["--fetch"])
        for paid in (XBRL_MEMBERS, EX21_JUDGE, MODEL_ARM, RESOLVE_JUDGE, VERIFY_CORPUS, NAME_ENTITIES):
            self.assertEqual(commands[len(DRY_ORDER) - 1 - DRY_ORDER[::-1].index(paid)][-2:], MODEL)
        self.assertIn("up to 17 model runs", out)
        self.assertFalse(any(self.root.iterdir()))

    def write_anchors(self, name="cars.json"):
        path = self.root / name
        path.write_text(json.dumps({"anchors": [{"key": "ford", "role": "maker", "cik": "0000037996",
                                                 "expected_name": "FORD MOTOR"}]}), encoding="utf-8")
        return path

    def test_an_anchor_file_takes_the_place_of_the_prototype_set(self):
        path = self.write_anchors()
        for argv, environ in ((["sec", "--anchors", "cars.json"], AGENT), (["sec"], {**AGENT, "LINKGRAPH_ANCHORS": str(path)})):
            with self.subTest(argv=argv):
                fake = FakeRunner(self.root)
                code, out = self.run_book(argv, fake, environ)
                self.assertEqual(code, 0, out)
                fetches = [args for module, args in fake.calls if module == FETCH]
                self.assertEqual(fetches[0], ["--survey", "--anchors", str(path)])
                self.assertEqual(fetches[2], ["--all-years", "--anchors", str(path)])
                self.assertIn("cars_survey.json", out)

    def test_a_malformed_anchor_file_is_refused_before_anything_runs(self):
        (self.root / "bad.json").write_text("{}", encoding="utf-8")
        fake = FakeRunner(self.root)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.run_book(["sec", "--anchors", "bad.json"], fake)
        self.assertEqual(fake.calls, [])

    def test_a_full_run_runs_the_same_commands_and_passes(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["all", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.modules(), ORDER)
        self.assertIn(f"{len(ORDER)} command(s) ran.", out)
        self.assertIn("--score", out)

    def test_a_corpus_fetches_no_semiconductor_anchor_and_keeps_to_its_own_files(self):
        path = self.write_anchors()
        for argv, environ in ((["all", *MODEL, "--anchors", "cars.json", "--corpus", "cars"], AGENT),
                              (["all", *MODEL], {**AGENT, "LINKGRAPH_ANCHORS": str(path), "LINKGRAPH_CORPUS": "cars"})):
            with self.subTest(argv=argv):
                for written in (self.root / runbook.ANNOTATION).glob("corpus_cars_links*"):
                    written.unlink()
                fake = FakeRunner(self.root)
                code, out = self.run_book(argv, fake, environ)
                self.assertEqual(code, 0, out)
                self.assertEqual(fake.modules(), CORPUS_SEC + CORPUS_RESOLVE + CORPUS_CHAIN)
                fetches = [args for module, args in fake.calls if module == FETCH]
                self.assertEqual(fetches, [["--survey", "--anchors", str(path), "--corpus", "cars"],
                                           ["--all-years", "--anchors", str(path), "--corpus", "cars"],
                                           ["--verify", "--corpus", "cars"]])
                for module in (XBRL_MEMBERS, MODEL_ARM):
                    self.assertTrue(all(flag(args, "--manifest") == "corpus_cars_manifest.json"
                                        for m, args in fake.calls if m == module))
                self.assertTrue(all(flag(args, "--links") == "corpus_cars_links.json"
                                    for m, args in fake.calls if m in (CORPUS, VERIFY_CORPUS, NAME_ENTITIES)))
                self.assertEqual([args for m, args in fake.calls if m == RESOLVE],
                                 [["--fetch", "--links", "corpus_cars_links.json"]])
                loads = [args for m, args in fake.calls if m == LOAD]
                self.assertTrue(all(flag(args, "--db").endswith("graph/corpus_cars.sqlite") for args in loads))
                self.assertTrue(all(flag(args, "--manifest").endswith("corpus_cars_manifest.json") for args in loads))
                self.assertTrue(all(Path(flag(args, "--out")).name.startswith("corpus_cars_")
                                    for m, args in fake.calls if m == EXPORT))
                self.assertFalse((self.root / runbook.ANNOTATION / runbook.ALL_LINKS).exists())
                self.assertFalse((self.root / RESOLUTION).exists())
                self.assertIn("corpus cars", out)
                self.assertIn("--draw-corpus cars", out)

    def test_a_corpus_dry_run_makes_the_chain_runs_only(self):
        self.write_anchors()
        fake = FakeRunner(self.root)
        code, out = self.run_book(["all", *MODEL, "--anchors", "cars.json", "--corpus", "cars", "--dry-run"], fake, environ={})
        self.assertEqual(code, 0, out)
        modules = [line[2:].split()[2] for line in out.splitlines() if line.startswith("$ ")]
        for skipped in (HYBRID, LLM_ARM, VERIFY, COMPARE, RESOLVE_JUDGE):
            self.assertNotIn(skipped, modules)
        self.assertIn(f"{runbook.CHAIN_RUNS} model runs: the production chain only", out)

    def test_a_corpus_sheet_in_labels_is_run_by_the_arms(self):
        self.write_anchors()
        fake = FakeRunner(self.root)
        fake.write(runbook.LABELS / "relations_corpus_cars.csv")
        fake.write(runbook.ANNOTATION / "corpus_cars_manifest.json", json.dumps({"slots": {}}))
        code, out = self.run_book(["models", *MODEL, "--anchors", "cars.json", "--corpus", "cars"], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.modules()[:4], [HYBRID, LLM_ARM, VERIFY, COMPARE])
        self.assertTrue(all(args[0].endswith("relations_corpus_cars.csv") for m, args in fake.calls if m in (HYBRID, LLM_ARM)))
        self.assertIn(f"{run_count(1)} model runs", out)

    def test_a_corpus_needs_an_anchor_file_and_a_valid_name(self):
        self.write_anchors()
        for argv in (["sec", "--corpus", "cars"], ["sec", "--anchors", "cars.json", "--corpus", "Cars!"],
                     ["sec", "--anchors", "cars.json", "--corpus", "semis"]):
            with self.subTest(argv=argv):
                fake = FakeRunner(self.root)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    self.run_book(argv, fake)
                self.assertEqual(fake.calls, [])

    def test_a_corpus_resolve_stage_stops_before_its_links_exist(self):
        self.write_anchors()
        fake = FakeRunner(self.root)
        code, out = self.run_book(["resolve", "--anchors", "cars.json", "--corpus", "cars"], fake)
        self.assertEqual(code, 1)
        self.assertIn("corpus_cars_links.json is missing", out)
        self.assertEqual(fake.calls, [])

    def test_a_second_runbook_is_refused_and_the_lock_is_released(self):
        lock = self.root / "linkgraph" / "annotation" / ".runbook.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text("1\n")
        fake = FakeRunner(self.root)
        code, out = self.run_book(["all", *MODEL], fake)
        self.assertEqual((code, fake.modules()), (1, []))
        self.assertIn("Another runbook is running", out)
        lock.unlink()
        self.assertEqual(self.run_book(["all", *MODEL], FakeRunner(self.root))[0], 0)
        self.assertFalse(lock.exists())

    def test_a_slow_pattern_warns_and_the_corpus_pass_still_runs(self):
        slow = ("linkgraph.extract.rules.CUSTOMER_PATTERNS: 62 times slower on text 8 times longer, on repeated 'Abc, ': '(x)'\n"
                "88 patterns checked; 1 slow\n")
        fake = FakeRunner(self.root, printed={PATTERNS: slow})
        code, out = self.run_book(["sec"], fake)
        self.assertEqual(code, 0, out)
        self.assertIn(CORPUS, fake.modules())
        self.assertIn("warning: pattern_speed: linkgraph.extract.rules.CUSTOMER_PATTERNS: 62 times slower", out)

    def test_a_pattern_check_that_breaks_warns_and_does_not_stop(self):
        fake = FakeRunner(self.root, fail={PATTERNS})
        code, out = self.run_book(["sec"], fake)
        self.assertEqual(code, 0, out)
        self.assertIn(LOAD, fake.modules())
        self.assertIn("warning: pattern_speed: the check did not finish", out)

    def test_a_failing_command_stops_the_run_and_later_stages(self):
        fake = FakeRunner(self.root, fail={CORPUS})
        code, out = self.run_book(["sec", "resolve"], fake)
        self.assertEqual(code, 1)
        self.assertEqual(fake.modules()[-1], CORPUS)
        self.assertNotIn(LOAD, fake.modules())
        self.assertNotIn(RESOLVE, fake.modules())
        self.assertIn("STOPPED in sec", out)
        self.assertIn("Not run: resolve", out)

        fake = FakeRunner(self.root, fail={HYBRID})
        code, out = self.run_book(["resolve", "models", *MODEL], fake)
        self.assertEqual(code, 1)
        self.assertIn("STOPPED in models", out)
        self.assertIn("then run: python -m linkgraph.annotation.resolve_semis --score", out)

    def test_a_name_mismatch_stops_the_survey_until_accepted(self):
        mismatch = {**ROW, "key": "onto", "edgar_name": "NANOMETRICS INC", "name_matches": False}
        fake = FakeRunner(self.root, survey=(ROW, mismatch))
        code, out = self.run_book(["sec"], fake)
        self.assertEqual(code, 1)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("NANOMETRICS INC  <- EDGAR name does not contain the expected name", out)
        self.assertIn("--accept-survey", out)

        (self.root / SURVEY).unlink()        # so the second survey is fresh even where file times are coarse
        fake = FakeRunner(self.root, survey=(ROW, mismatch))
        code, out = self.run_book(["sec", "--accept-survey"], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.calls[1], (FETCH, ["--all-years"]))
        self.assertIn("warning: survey: accepted after checking: onto", out)

    def test_a_survey_error_stops_even_when_accepted(self):
        fake = FakeRunner(self.root, survey=(ROW, {"key": "atmel", "role": "acquired", "identifier": "872448", "error": "no such CIK"}))
        code, out = self.run_book(["sec", "--accept-survey"], fake)
        self.assertEqual(code, 1)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("could not read atmel", out)

    def test_a_survey_that_writes_nothing_stops(self):
        fake = FakeRunner(self.root, fail={FETCH})
        code, out = self.run_book(["sec"], fake)
        self.assertEqual(code, 1)
        self.assertIn("did not write", out)

    def test_survey_rules(self):
        self.assertEqual(survey_problems(ROW), [])
        self.assertEqual(survey_problems({**ROW, "first_year": 2021}), ["short history: first 10-K in 2021"])
        self.assertEqual(survey_problems({**ROW, "first_year": None, "html_ten_ks": 0}),
                         ["no HTML 10-K", "short history: first 10-K in None"])

    def test_a_registrant_is_late_seven_years_into_the_study(self):
        self.assertEqual(LATE_START, 2016)
        self.assertEqual(survey_problems({**ROW, "first_year": 2016}), [])
        self.assertEqual(survey_problems({**ROW, "first_year": 2017}), ["short history: first 10-K in 2017"])

    def test_cutoffs_every_five_years_after_five_years_of_filings(self):
        self.assertEqual(cutoffs(2009, 2025), ["2015-01-01", "2020-01-01", "2025-01-01"])
        self.assertEqual(cutoffs(2009, 2024), ["2015-01-01", "2020-01-01", "2025-01-01"])
        self.assertEqual(cutoffs(2009, 2023), ["2015-01-01", "2020-01-01"])
        self.assertEqual(cutoffs(2009, 2029), ["2015-01-01", "2020-01-01", "2025-01-01", "2030-01-01"])
        self.assertEqual(cutoffs(2010, 2025), ["2015-01-01", "2020-01-01", "2025-01-01"])
        self.assertEqual(cutoffs(2011, 2014), [])

    def test_filing_years_come_from_the_fetched_filings_of_the_manifest(self):
        manifest = self.root / "manifest.json"
        self.assertEqual(filing_years(manifest), (2009, 2025))
        manifest.write_text(json.dumps({"slots": {}}))
        self.assertEqual(filing_years(manifest), (2009, 2025))
        manifest.write_text(json.dumps({"slots": {
            "a_2011": {"status": "ok", "filing_date": "2011-02-01"}, "a_2027": {"status": "ok", "filing_date": "2027-03-01"},
            "a_2008": {"status": "failed", "filing_date": "2008-03-01"}}}))
        self.assertEqual(filing_years(manifest), (2011, 2027))

    def test_the_recorded_all_years_views_keep_their_names(self):
        manifest = Path(runbook.__file__).with_name(runbook.ALL_MANIFEST_NAME)
        if not manifest.exists():
            self.skipTest(f"{manifest} is not fetched")
        self.assertEqual(cutoffs(*filing_years(manifest))[:3], ["2015-01-01", "2020-01-01", "2025-01-01"])

    def test_the_views_follow_the_manifest_the_run_fetched(self):
        manifest = self.root / runbook.ANNOTATION / runbook.ALL_MANIFEST_NAME
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"slots": {"a_2009": {"status": "ok", "filing_date": "2009-02-01"},
                                                  "a_2030": {"status": "ok", "filing_date": "2030-02-01"}}}))
        (manifest.parent / runbook.ALL_LINKS).write_text("{}")
        fake = FakeRunner(self.root)
        fake.write_verdicts()
        code, out = self.run_book(["resolve"], fake)
        self.assertEqual(code, 0, out)
        self.assertTrue(all(flag(args, "--out").endswith("_semantic.gexf") for module, args in fake.calls if module == EXPORT))
        self.assertEqual([flag(args, "--cutoff") for module, args in fake.calls if module == EXPORT],
                         ["2015-01-01", "2020-01-01", "2025-01-01", "2030-01-01"])

    def test_no_view_is_written_without_exactly_one_semantic_check(self):
        links = self.root / runbook.ANNOTATION / runbook.ALL_LINKS
        links.parent.mkdir(parents=True)
        links.write_text("{}")
        for names, said in (((), "no complete semantic check"), (("a", "b"), "--semantic MODEL@PROMPT")):
            fake = FakeRunner(self.root)
            for name in names:
                fake.write_verdicts(name)
            code, out = self.run_book(["resolve"], fake)
            with self.subTest(names=names):
                self.assertEqual(code, 0, out)
                self.assertNotIn(EXPORT, fake.modules())
                self.assertIn(said, out)

    def test_models_refuses_to_start_without_a_model(self):
        for argv in (["models"], ["all"]):
            fake = FakeRunner(self.root)
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_book(argv, fake)
            self.assertEqual(fake.calls, [])

    def test_a_missing_output_file_is_a_failure(self):
        fake = FakeRunner(self.root, silent={LOAD})
        code, out = self.run_book(["sec"], fake)
        self.assertEqual(code, 1)
        self.assertIn("semis_all.sqlite is missing", out)
        self.assertNotIn(EXPORT, fake.modules())

        fake = FakeRunner(self.root, silent={HYBRID})
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 1)
        self.assertIn("never_written.json is missing", out)
        self.assertEqual(fake.modules(), [HYBRID])

    def test_a_missing_user_agent_stops_sec_before_any_command(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["sec"], fake, environ={})
        self.assertEqual(code, 1)
        self.assertEqual(fake.calls, [])
        self.assertIn("SEC_USER_AGENT", out)

    def test_an_existing_resolution_sheet_is_left_alone(self):
        (self.root / RESOLUTION).parent.mkdir(parents=True)
        (self.root / RESOLUTION).write_text("mention,verdict\nApple,right\n", encoding="utf-8")
        fake = FakeRunner(self.root)
        code, out = self.run_book(["resolve"], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.calls, [(RESOLVE, ["--fetch"]), (SUCCESSIONS, [])])
        self.assertIn("already holds verdicts or notes", out)
        self.assertIn("graph was not rebuilt", out)

    def sheet(self, *rows, header="mention,cik,verdict,notes"):
        path = self.root / RESOLUTION
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\ufeff" + "\n".join((header, *rows)) + "\n", encoding="utf-8")
        return path

    def test_a_sheet_with_notes_only_counts_as_judged(self):
        path = self.sheet("Apple,,,looks like Apple Inc.")
        code, out = self.run_book(["resolve"], FakeRunner(self.root))
        self.assertEqual(code, 0, out)
        self.assertIn("already holds verdicts or notes", out)
        self.assertIn("looks like Apple Inc.", path.read_text(encoding="utf-8"))

    def test_an_unjudged_sheet_is_written_again_and_the_graph_rebuilt(self):
        self.sheet("Apple,0000320193,,", "Foxconn,,,")
        (self.root / runbook.ANNOTATION / runbook.ALL_LINKS).write_text("{}")
        fake = FakeRunner(self.root, written={RESOLVE: "mention,cik,verdict,notes\nApple,0000320193,,\nFoxconn,0000000007,,\n"})
        code, out = self.run_book(["resolve"], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.modules(), RESOLVE_STAGE)
        self.assertIn("2 -> 2 mention(s), 1 -> 2 resolved, 1 row(s) changed", out)
        self.assertIn("Foxconn,0000000007", (self.root / RESOLUTION).read_text(encoding="utf-8"))
        self.assertEqual(sorted(p.name for p in (self.root / RESOLUTION).parent.iterdir()), ["resolution_dev.csv"])

    def test_a_failed_regeneration_puts_the_old_sheet_back(self):
        path = self.sheet("Apple,0000320193,,")
        before = path.read_bytes()

        class FailsToWrite(FakeRunner):
            def __call__(self, argv, cwd):
                if argv[2] == RESOLVE and "--fetch" not in argv:
                    self.calls.append((argv[2], argv[3:]))
                    return 1, "Traceback: it broke\n"
                return super().__call__(argv, cwd)
        code, out = self.run_book(["resolve"], FailsToWrite(self.root))
        self.assertEqual(code, 1)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["resolution_dev.csv"])

    def test_a_dry_run_moves_no_sheet(self):
        path = self.sheet("Apple,0000320193,,")
        code, out = self.run_book(["resolve", "--dry-run"], FakeRunner(self.root), environ={})
        self.assertEqual(code, 0, out)
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["resolution_dev.csv"])
        self.assertIn("first moves aside", out)

    def test_the_real_runner_echoes_and_captures_output(self):
        echoed = io.StringIO()
        with contextlib.redirect_stdout(echoed):
            result = runbook.run_subprocess([sys.executable, "-c", "print('hi'); raise SystemExit(3)"], self.root)
        self.assertEqual(result, (3, "hi\n"))
        self.assertEqual(echoed.getvalue(), "hi\n")

    def test_the_gate_1_sheets_run_only_once_they_are_in_labels(self):
        for sheet in runbook.EVAL_SHEETS:
            (self.root / sheet).parent.mkdir(parents=True, exist_ok=True)
            (self.root / sheet).write_text("row_id,frame,text,relationships,notes\n", encoding="utf-8")
        fake = FakeRunner(self.root)
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.modules(), [HYBRID, LLM_ARM, VERIFY] * 5 + [COMPARE])
        self.assertEqual([Path(args[0]).stem for module, args in fake.calls if module == HYBRID],
                         ["relations_dev", "relations_holdout", "relations_fresh", "relations_eval", "relations_recall"])
        self.assertIn("up to 23 model runs", out)
        self.assertIn("python -m linkgraph.annotation.score_recall", out)

        (self.root / runbook.EVAL_SHEETS[1]).unlink()
        fake = FakeRunner(self.root)
        code, out = self.run_book(["models", *MODEL, "--dry-run"], fake)
        commands = [line[2:].split() for line in out.splitlines() if line.startswith("$ ")]
        self.assertEqual([c[2] for c in commands], [HYBRID, LLM_ARM, VERIFY] * 4 + [COMPARE] + CHAIN)
        self.assertIn("up to 20 model runs", out)
        self.assertNotIn("score_recall", out)

    def test_partial_model_runs_are_warned_about(self):
        fake = FakeRunner(self.root, printed={
            HYBRID: "3 passage(s) routed, 1 request(s), 0 failed, 0 unsupported quote(s) dropped.\n",
            LLM_ARM: "5 request(s), 0 unsupported quote(s) dropped, 2 failed reply(ies), not cached.\n",
            VERIFY: "Partial: 1 claim(s) failed and were dropped; scoring this file understates recall.\n"})
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertIn("warning: llm_arm on relations_holdout: 2 failed", out)
        self.assertIn("warning: verify on relations_dev: Partial: 1 claim(s) failed", out)
        self.assertNotIn("0 failed", out.split("== summary ==")[1])
        self.assertIn("Some model runs were partial", out)

    def test_the_chain_reads_the_corpus_after_its_judgements_and_before_the_check(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["sec", "resolve", "models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        modules = fake.modules()
        chain = modules[modules.index(COMPARE) + 1:]
        self.assertEqual(chain, CHAIN)
        self.assertEqual([args for module, args in fake.calls if module == CORPUS][-3:],
                         [[], ["--manifest", runbook.ALL_MANIFEST_NAME, "--links", runbook.ALL_LINKS],
                          ["--links", runbook.ALL_LINKS, "--summary"]])
        self.assertNotIn("Some model runs were partial", out)

    def test_successions_are_asked_only_with_a_user_agent(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["sec", "resolve", "models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        asked = [args for module, args in fake.calls if module == SUCCESSIONS]
        self.assertEqual(asked, [[], MODEL])
        modules = fake.modules()
        self.assertLess(modules.index(EX21_JUDGE), len(modules) - 1 - modules[::-1].index(SUCCESSIONS))
        self.assertLess(len(modules) - 1 - modules[::-1].index(SUCCESSIONS), modules.index(MODEL_ARM))

        fake = FakeRunner(self.root)
        code, out = self.run_book(["models", *MODEL], fake, environ={})
        self.assertEqual(code, 0, out)
        self.assertNotIn(SUCCESSIONS, fake.modules())
        self.assertIn("warning: successions not asked: fetching their filings needs SEC_USER_AGENT", out)

    def test_models_without_a_fetched_corpus_runs_the_arms_alone_and_says_so(self):
        fake = FakeRunner(self.root)
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertEqual(fake.modules(), ARMS)
        self.assertIn("semis_all_manifest.json is missing", out)

    def test_the_resolvers_judgements_wait_for_the_sec_names(self):
        fake = FakeRunner(self.root)
        self.assertEqual(self.run_book(["sec"], fake)[0], 0)
        fake = FakeRunner(self.root)
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertNotIn(RESOLVE_JUDGE, fake.modules())
        self.assertIn(VERIFY_CORPUS, fake.modules())
        self.assertIn("the resolver's judgements were not asked", out)

    def test_work_left_by_a_chain_run_is_warned_about(self):
        fake = FakeRunner(self.root, printed={
            EX21_JUDGE: "jurisdiction: 40 answered, 40 asked now\n"
                        "lines: 0 answered, 0 asked now\n",
            MODEL_ARM: "3 filing(s), 90 routed passage(s), 90 to ask: 9 request(s), 2 passage(s) without a usable "
                       "reply. Run corpus_links again to read the answers.\n"})
        self.assertEqual(self.run_book(["sec"], FakeRunner(self.root))[0], 0)
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        self.assertIn("warning: model_arm: 2 without a usable answer", out)
        self.assertIn("Some model runs were partial", out)

    def test_the_graph_loads_the_one_naming_run_of_the_current_prompt_on_these_links(self):
        fake = FakeRunner(self.root)
        self.assertEqual(self.run_book(["sec"], fake)[0], 0)
        stale = fake.write_entities("m", "name_entity-000000000000")
        code, out = self.run_book(["models", *MODEL], fake)
        self.assertEqual(code, 0, out)
        loads = [args for module, args in fake.calls if module == LOAD]
        self.assertEqual(Path(flag(loads[-1], "--entities")).name, fake.write_entities().name)
        self.assertNotIn(str(stale.relative_to(self.root)), loads[-1])

        fake.write_entities("other")
        fake.calls.clear()
        runbook.Runbook(root=self.root, runner=fake).build_graph()
        self.assertNotIn("--entities", [args for module, args in fake.calls if module == LOAD][-1])

    def test_partial_warnings_read_each_runs_phrasing(self):
        self.assertEqual(partial_warnings("7 request(s), 3 without a usable answer."),
                         ["3 without a usable answer"])
        self.assertEqual(partial_warnings("0 passage(s) without a usable reply"), [])

    def test_the_run_count_is_three_arms_a_sheet_and_the_chain(self):
        self.assertEqual((run_count(3), run_count(5)), (17, 23))


if __name__ == "__main__":
    unittest.main()
