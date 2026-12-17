"""The semantic check over a whole links file, offline: the verifier's rows from saved passages, verdicts stored at load,
and the snapshot, export and runbook that read them."""

import hashlib
import io
import json
import re
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from linkgraph.annotation import corpus_links, rollout_forms, runbook, verify_corpus
from linkgraph.core.errors import LinkgraphError
from linkgraph.extract import verify
from linkgraph.llm.model import ModelError
from linkgraph.store import Store
from linkgraph.store.export import chosen_semantic, edges
from linkgraph.store.load import load, read_verdicts, semantic_outcome
from linkgraph.store.load import main as load_main
from linkgraph.store.temporal import NO_SEMANTIC_RUN, CheckOutcome, Provenance, chosen_run, semantic_runs
from tests.test_store_load import INGESTED, link
from tests.test_verify import FakeClient

CUTOFF = datetime(2025, 1, 1, tzinfo=timezone.utc)
RUN = ("test-model", "verify_v1")


def passage(text: str) -> dict:
    return {"section": "item_7", "heading": "Customers", "text": text}


def slots() -> dict:
    """One NVIDIA filing: two text links on one passage, a table link on the same block, an XBRL link and a subsidiary."""
    links = [link("nvidia_2024", "Dell"), link("nvidia_2024", "Milpitas"),
             link("nvidia_2024", "Dell", source="table", quote="Dell 22%"),
             link("nvidia_2024", "Apple", source="xbrl", narrative_id=""),
             link("nvidia_2024", "NVIDIA GmbH", "subsidiary")]
    return {"nvidia_2024": {"links": links, "passages": {"text:n1": passage("Dell accounted for 22%. We own buildings in Milpitas."),
                                                         "table:n1": passage("Customers: || Dell 22%")}}}


def verdict(name: str, corrected: str = "") -> dict:
    return {"verdict": name, "corrected_status": corrected, "reason": "r"}


def run_file(slots_: dict, by_ordinal: dict, complete: bool = True) -> dict:
    raw = json.dumps(slots_).encode()
    return {"prompt_version": RUN[1], "model": RUN[0], "code_tag": "code-000000000000", "links": "l.json",
            "links_sha256": hashlib.sha256(raw).hexdigest(), "complete": complete,
            "verdicts": {"nvidia_2024": {str(k): v for k, v in by_ordinal.items()}}}


class WorkTest(unittest.TestCase):
    def test_one_row_per_cited_passage_and_method_with_claims_in_link_order(self):
        rows, claims, owners = verify_corpus.work(slots())
        self.assertEqual([r["row_id"] for r in rows], ["nvidia_2024|text:n1", "nvidia_2024|table:n1"])
        self.assertEqual([c["counterparty"] for c in claims["nvidia_2024|text:n1"]], ["Dell", "Milpitas"])
        self.assertEqual(owners["nvidia_2024|text:n1"], [("nvidia_2024", 0), ("nvidia_2024", 1)])
        self.assertEqual(owners["nvidia_2024|table:n1"], [("nvidia_2024", 2)])
        self.assertEqual(rows[1]["text"], "Customers: || Dell 22%")

    def test_a_links_file_without_passages_is_refused(self):
        old = slots()
        del old["nvidia_2024"]["passages"]
        with self.assertRaises(SystemExit):
            verify_corpus.work(old)

    def test_verdicts_go_back_to_their_links(self):
        _, _, owners = verify_corpus.work(slots())
        audit = {"nvidia_2024|text:n1": [verdict("supported"), {**verdict("wrong_role"), "corrected_role": "supplier"}],
                 "nvidia_2024|table:n1": [verdict("wrong_status", "past")]}
        by_link = verify_corpus.verdicts_by_link(audit, owners)
        self.assertEqual(by_link["nvidia_2024"]["1"]["corrected_role"], "supplier")
        self.assertEqual(by_link["nvidia_2024"]["2"]["corrected_status"], "past")
        self.assertEqual({k: v["verdict"] for k, v in by_link["nvidia_2024"].items()},
                         {"0": "supported", "1": "wrong_role", "2": "wrong_status"})


class RetryVerdictsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.out = self.root / "verdicts.json"
        self.work = verify_corpus.work(slots())
        self.kept = {**verdict("not_stated"), "reason": "Keep the original reason."}
        self.saved = {**run_file(slots(), {0: self.kept, 1: verdict("failed"), 2: verdict("failed")}),
                      "model": "m", "prompt_version": verify.PROMPT_VERSION, "failed": 2}
        self.out.write_text(json.dumps(self.saved))

    def run_retry(self, client, size=10):
        with redirect_stdout(io.StringIO()):
            verify_corpus.retry_failed(self.out, self.saved["links_sha256"], self.work, client, "m", self.root / "cache", size, 1)

    def test_retries_disconnects_and_resends_only_unresolved_claims(self):
        class Flaky(FakeClient):
            def __init__(self):
                super().__init__(lambda p, c: {"verdict": "not_stated", "flow": "not_stated", "kind": "company"})
                self.attempts = []

            def turn(self, request, callbacks):
                text = request.history[0]["text"]
                self.attempts.append([json.loads(claim)["quote"] for claim in re.findall(r"(?m)^claim \d+: (.+)$", text)])
                if len(self.attempts) == 1:
                    raise ModelError("unreachable", "connection dropped")
                if len(self.attempts) == 2:
                    self.verdicts = [{"passage": 1, "claim": 1, "verdict": "not_stated", "flow": "not_stated", "kind": "company"}]
                else:
                    self.verdicts = None
                return super().turn(request, callbacks)

        client = Flaky()
        with self.assertLogs(verify.__name__, level="WARNING"), patch.object(verify.time, "sleep") as sleep:
            self.run_retry(client)
        sleep.assert_called_once_with(verify.TRANSPORT_RETRY_DELAYS[0])
        self.assertEqual(client.attempts, [["Milpitas quote", "Dell 22%"], ["Milpitas quote", "Dell 22%"], ["Dell 22%"]])
        saved = json.loads(self.out.read_text())
        self.assertEqual((saved["failed"], saved["counts"], saved["verdicts"]["nvidia_2024"]["0"]),
                         (0, {"not_stated": 3}, self.kept))

    def test_checkpoint_recovers_progress_when_a_later_batch_stops_the_run(self):
        def valid(passage, claim):
            return {"verdict": "not_stated", "flow": "not_stated", "kind": "company"}

        class Interrupted(FakeClient):
            def turn(self, request, callbacks):
                if self.requests:
                    raise ModelError("rejected", "account unavailable")
                return super().turn(request, callbacks)

        def in_order(batches, ask, jobs):
            for batch in batches:
                yield batch, ask(batch)

        with patch.object(verify.llm_arm, "asked", in_order), self.assertRaises(ModelError):
            self.run_retry(Interrupted(valid), size=1)
        self.assertEqual(json.loads(self.out.read_text()), self.saved)
        checkpoint = self.out.with_suffix(".retry.jsonl")
        self.assertTrue(checkpoint.is_file())
        # A restart can recover the finished claim from its checkpoint alone.
        for path in (self.root / "cache").glob("*.json"):
            path.unlink()
        again = FakeClient(valid)
        self.run_retry(again, size=1)
        self.assertEqual(len(again.requests), 1)
        self.assertIn("Dell 22%", again.requests[0])
        self.assertEqual(json.loads(self.out.read_text())["failed"], 0)
        self.assertFalse(checkpoint.is_file())


class FormsRolloutTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.model = "test-model"
        annual = self.root / "annual.json"
        annual.write_bytes(b"{}")
        self.annual_verdicts = self.root / "annual_verdicts.json"
        identity = {"model": self.model, "prompt_version": verify.PROMPT_VERSION}
        self.annual_verdicts.write_text(json.dumps({**identity, "links_sha256": hashlib.sha256(b"{}").hexdigest()}))
        (self.root / "semis_8k_manifest.json").write_text(json.dumps({"slots": {"filing": {"status": "ok"}}}))
        raw = json.dumps({"filing": {"model_extraction": {"unanswered": 0}}}).encode()
        (self.root / "semis_8k_links.json").write_bytes(raw)
        for form in ("8k", "10q"):
            path = self.root / f"semis_{form}_links.verdicts.{self.model}.{verify.PROMPT_VERSION}.json"
            path.write_text(json.dumps({**identity, "links_sha256": hashlib.sha256(raw).hexdigest(), "complete": True,
                                        "failed": 1, "verdicts": {"filing": {"0": verdict("failed")}}}))

    def test_the_8k_exclusion_skips_retries_and_keeps_the_10q_gate(self):
        with patch.object(rollout_forms, "load_dotenv"), patch.dict(rollout_forms.os.environ, {"SEC_USER_AGENT": "Test test@example.com"}), \
                patch.object(rollout_forms.subprocess, "run") as run, redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "1 10-Q claims await semantic verdicts"):
                rollout_forms.rollout(self.root, "annual.json", self.annual_verdicts, self.model, False, exclude_unresolved_8k=1)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual(commands[0][2], "linkgraph.store.load")
        self.assertIn(str(self.root / "graph/semis_through_8k.sqlite"), commands[0])
        self.assertEqual(commands[1][2], "linkgraph.annotation.fetch_forms")
        self.assertIn("10-Q", commands[1])
        self.assertEqual(commands[-1][2], "linkgraph.annotation.verify_corpus")
        self.assertIn("semis_10q_links.json", commands[-1])
        self.assertEqual(sum("linkgraph.store.load" in command for command in commands), 1)

    def test_the_exclusion_limit_is_checked_before_building(self):
        with patch.object(rollout_forms, "load_dotenv"), patch.dict(rollout_forms.os.environ, {"SEC_USER_AGENT": "Test test@example.com"}), \
                patch.object(rollout_forms.subprocess, "run") as run:
            with self.assertRaisesRegex(SystemExit, "exclusion limit is 0"):
                rollout_forms.rollout(self.root, "annual.json", self.annual_verdicts, self.model, False, exclude_unresolved_8k=0)
        run.assert_not_called()


class CitedPassagesTest(unittest.TestCase):
    def test_each_cited_passage_is_saved_once_as_the_model_read_it(self):
        from linkgraph.extract.model_arm import Passage
        text = Passage("n1", "text", "item_7", "A > B", "Dell accounted for 22%.", ())
        table = Passage("n2", "table", "item_8", "A", "Customers || Dell 22%", ("Customers", "Dell 22%"))
        out = corpus_links.cited_passages([(text, None), (table, None), (text, None)])
        self.assertEqual(out, {"llm:n1": {"section": "item_7", "heading": "A > B", "text": "Dell accounted for 22%."},
                               "llm:n2": {"section": "item_8", "heading": "A", "text": "Customers || Dell 22%"}})

class StoredTest(unittest.TestCase):
    def build(self, by_ordinal: dict) -> Store:
        data = slots()
        run = {**run_file(data, by_ordinal), "sha256": "f" * 64}
        store = Store()
        load(store, data, {"nvidia_2024": "2024-02-20T21:00:00.000Z"}, INGESTED, verdicts=[run])
        return store

    def outcomes(self, store: Store) -> dict:
        return {row[0]: (row[1], json.loads(row[2])) for row in store.db.execute(
            "SELECT a.raw_counterparty || ':' || a.method, c.outcome, c.reasons FROM check_outcomes c "
            "JOIN assertions a ON a.id = c.assertion_id")}

    def test_outcomes_by_verdict_and_none_for_exhibit_21(self):
        store = self.build({0: verdict("supported"), 1: verdict("wrong_counterparty"), 2: verdict("wrong_status", "past")})
        self.assertEqual(self.outcomes(store), {
            "Dell:text": ("pass", ["verdict supported"]), "Milpitas:text": ("fail", ["verdict wrong_counterparty"]),
            "Dell:table": ("fail", ["verdict wrong_status", "corrected_status past"]), "Apple:xbrl": ("not_checked", ["no_passage"])})

    def test_a_claim_the_model_never_answered_is_not_checked_and_hidden(self):
        store = self.build({0: verdict("failed"), 1: verdict("wrong_counterparty"), 2: verdict("supported")})
        self.assertEqual(self.outcomes(store)["Dell:text"], ("not_checked", ["verdict failed"]))
        # Dell's table claim passed, so Dell stays, on that claim alone; the XBRL link to Apple is never checked and stays.
        self.assertEqual({e.target: e.evidence_count for e in edges(store, CUTOFF, semantic=RUN) if e.type == "supplies_to"},
                         {"name:dell": 1, "name:apple": 1})

    def test_a_corrected_role_is_recorded_and_a_v1_wrong_role_needs_none(self):
        store = self.build({0: {"verdict": "wrong_role", "corrected_role": "supplier", "corrected_status": "",
                                "flow": "counterparty_to_issuer", "reason": "r"},
                            1: verdict("wrong_role"), 2: verdict("supported")})
        outcomes = self.outcomes(store)
        self.assertEqual(outcomes["Dell:text"], ("fail", ["verdict wrong_role", "corrected_role supplier",
                                                          "flow counterparty_to_issuer"]))
        self.assertEqual(outcomes["Milpitas:text"], ("fail", ["verdict wrong_role"]))

    def test_a_text_link_without_a_verdict_stops_the_load(self):
        with self.assertRaises(ValueError):
            self.build({0: verdict("supported"), 2: verdict("supported")})
        self.assertIsNone(semantic_outcome({"source": "ex21"}, None))

    def test_a_counterparty_that_is_not_a_named_company_fails_and_is_hidden(self):
        store = self.build({0: {**verdict("supported"), "kind": "company"}, 1: {**verdict("supported"), "kind": "not_a_company"},
                            2: {**verdict("supported"), "kind": "unnamed_company"}})
        outcomes = self.outcomes(store)
        self.assertEqual(outcomes["Dell:text"], ("pass", ["verdict supported", "kind company"]))
        self.assertEqual(outcomes["Milpitas:text"], ("fail", ["verdict supported", "kind not_a_company"]))
        self.assertEqual(outcomes["Dell:table"], ("fail", ["verdict supported", "kind unnamed_company"]))
        self.assertEqual({e.target: e.evidence_count for e in edges(store, CUTOFF, semantic=RUN) if e.type == "supplies_to"},
                         {"name:dell": 1, "name:apple": 1})

    def test_the_filter_hides_only_denied_links_and_recounts_evidence(self):
        store = self.build({0: verdict("supported"), 1: verdict("wrong_counterparty"), 2: verdict("not_stated")})
        targets = lambda links: {e.target: e.evidence_count for e in links if e.type == "supplies_to"}
        self.assertEqual(targets(edges(store, CUTOFF)), {"name:dell": 2, "name:milpitas": 1, "name:apple": 1})
        self.assertEqual(targets(edges(store, CUTOFF, semantic=RUN)), {"name:dell": 1, "name:apple": 1})
        self.assertEqual(semantic_runs(store.db), [RUN])
        self.assertEqual(chosen_semantic(store, None), RUN)
        self.assertEqual(chosen_semantic(store, "test-model@verify_v1"), RUN)
        with self.assertRaises(SystemExit):
            chosen_semantic(store, "test-model@verify_v2")
        with self.assertRaises(ValueError):
            store.snapshot(CUTOFF, ("other-model", "verify_v1"))
        self.assertIsNone(chosen_semantic(Store(), None), "a graph with nothing to check has nothing to filter")

    @unittest.skipIf(find_spec("numpy") is None, "needs numpy")
    def test_research_reads_only_links_the_check_does_not_deny(self):
        from linkgraph.research.contracts import links_as_of
        store = self.build({0: verdict("supported"), 1: verdict("wrong_counterparty"), 2: verdict("not_stated")})
        self.assertEqual({link.target: link.evidence_count for link in links_as_of(store, CUTOFF)},
                         {"name:dell": 1, "name:apple": 1})

    def test_a_graph_with_unchecked_passage_links_is_refused(self):
        store = Store()
        store.document("d", CUTOFF, CUTOFF, CUTOFF, False)
        store.assert_(store.relationship("name:a", "name:b", "supplies_to"), "d", "asserts", "q",
                      provenance=Provenance(method="text", source_status="current"))
        with self.assertRaises(LinkgraphError):
            chosen_run(store.db)
        with self.assertRaisesRegex(SystemExit, "--no-semantic"):
            chosen_semantic(store, None)

    def test_several_runs_need_one_named(self):
        store = self.build({0: verdict("supported"), 1: verdict("wrong_counterparty"), 2: verdict("not_stated")})
        store.record_check_outcomes([CheckOutcome(1, "semantic", "code-ec04f5aff621", "pass", ("verdict supported",),
                                                  model="other", prompt_version="p", checked_at="2026-11-28T00:00:00+00:00")])
        with self.assertRaises(LinkgraphError):
            chosen_run(store.db)
        self.assertEqual(chosen_run(store.db, "test-model@verify_v1"), RUN)


class ReadVerdictsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.links = self.root / "l.json"
        self.links.write_text(json.dumps(slots()))
        self.digest = hashlib.sha256(self.links.read_bytes()).hexdigest()

    def write(self, run: dict, name: str = "l.verdicts.test-model.json") -> Path:
        path = self.root / name
        path.write_text(json.dumps(run))
        return path

    def test_a_partial_run_or_one_of_other_links_is_refused(self):
        with self.assertRaises(SystemExit):
            read_verdicts(self.write(run_file(slots(), {}, complete=False)), self.digest)
        with self.assertRaises(SystemExit):
            read_verdicts(self.write({**run_file(slots(), {}), "links_sha256": "0" * 64}), self.digest)
        self.assertEqual(read_verdicts(self.write(run_file(slots(), {})), self.digest)["model"], RUN[0])

    def test_a_refused_verdicts_file_leaves_the_existing_graph_in_place(self):
        manifest, db = self.root / "m.json", self.root / "g.sqlite"
        manifest.write_text(json.dumps({"slots": {"nvidia_2024": {"acceptance_datetime": "2024-02-20T21:00:00.000Z"}}}))
        db.write_bytes(b"the graph that was there")
        bad = self.write(run_file(slots(), {}, complete=False))
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
            load_main(["--db", str(db), "--links", str(self.links), "--manifest", str(manifest), "--replace", "--verdicts", str(bad)])
        self.assertEqual(db.read_bytes(), b"the graph that was there")
        self.assertFalse(db.with_name("g.sqlite.building").exists())

    def test_new_form_evidence_uses_its_own_links_file_and_availability(self):
        annual = {"nvidia_2024": {"links": [link("nvidia_2024", "Dell")]}}
        annual_run = self.write(run_file(annual, {0: verdict("supported")}))
        self.links.write_text(json.dumps(annual))
        slot = "nvidia_8k-0001045810-24-000010"
        form = {slot: {"links": [link(slot, "Dell", status="terminated", source="llm",
                                      available_at="2024-07-01T20:30:00+00:00")]}}
        form_links = self.root / "form.json"
        form_links.write_text(json.dumps(form))
        form_run = {**run_file(form, {}), "verdicts": {slot: {"0": verdict("supported")}}}
        checked_form = self.write(form_run, "form-verdicts.json")
        annual_manifest, form_manifest, db = (self.root / name for name in ("annual.json", "current.json", "g.sqlite"))
        annual_manifest.write_text(json.dumps({"slots": {"nvidia_2024": {"acceptance_datetime": "2024-02-20T21:00:00Z"}}}))
        form_manifest.write_text(json.dumps({"slots": {slot: {"acceptance_datetime": "2024-07-01T20:00:00Z", "form": "8-K"}}}))
        args = ["--db", str(db), "--links", str(self.links), str(form_links), "--manifest", str(annual_manifest),
                str(form_manifest), "--verdicts", str(annual_run)]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(load_main(args), 0)
        early = datetime(2024, 6, 30, tzinfo=timezone.utc)
        store = Store(str(db))
        self.assertEqual(store.snapshot(early)[0].status, "active")
        self.assertEqual(store.snapshot(CUTOFF)[0].status, "ended")
        self.assertEqual(store.snapshot(CUTOFF, RUN)[0].status, "active")
        self.assertEqual(dict(store.db.execute("SELECT document_id, links_sha256 FROM document_extractions")),
                         {"nvidia_2024": hashlib.sha256(self.links.read_bytes()).hexdigest(), slot: form_run["links_sha256"]})
        self.assertEqual([json.loads(row[0]) for row in store.db.execute(
            "SELECT reasons FROM check_outcomes WHERE outcome = 'not_checked'")], [[NO_SEMANTIC_RUN]])
        store.db.close()

        mismatched = self.write({**form_run, "links_sha256": hashlib.sha256(self.links.read_bytes()).hexdigest()}, "wrong.json")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            load_main(args + [str(mismatched), "--replace"])
        with redirect_stdout(io.StringIO()):
            self.assertEqual(load_main(args + [str(checked_form), "--replace"]), 0)
        store = Store(str(db))
        self.assertEqual(store.snapshot(CUTOFF, RUN)[0].status, "ended")
        store.db.close()

    def test_the_runbook_loads_only_complete_runs_of_the_current_links(self):
        book = runbook.Runbook(root=self.root)
        annotation = self.root / runbook.ANNOTATION
        annotation.mkdir(parents=True)
        links = annotation / runbook.ALL_LINKS
        links.write_text(json.dumps(slots()))
        stem = Path(runbook.ALL_LINKS).stem
        current = run_file(slots(), {})
        (annotation / f"{stem}.verdicts.a.json").write_text(json.dumps(current))
        (annotation / f"{stem}.verdicts.b.json").write_text(json.dumps({**current, "complete": False}))
        (annotation / f"{stem}.verdicts.c.json").write_text(json.dumps({**current, "links_sha256": "0" * 64}))
        self.assertEqual(book.verdicts(), [runbook.ANNOTATION / f"{stem}.verdicts.a.json"])


class ModelLinksAreChecked(unittest.TestCase):
    def test_a_model_link_takes_its_semantic_verdict(self):
        from linkgraph.store import load
        self.assertEqual(load.semantic_outcome({"source": "llm"}, {"verdict": "supported"})[0], "pass")


if __name__ == "__main__":
    unittest.main()
