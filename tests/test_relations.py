"""Relationship labels, scoring, and the LLM arm with a stand-in model."""

import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation.check_relations import compare, parse
from linkgraph.annotation.score_relations import same_firm, score
from linkgraph.extract import llm_arm
from linkgraph.extract.candidate import Candidate
from linkgraph.llm.model import END, LENGTH, TOOL_CALLS, ModelTurn, Tokens, ToolCall

PASSAGE = "In fiscal 2024, Apple Inc. accounted for 25% of net revenue. Sales to Dell Inc. were 11% of revenue."


def row(row_id="r001", frame="rule_named", relationships="", text=PASSAGE, issuer="Example Corp"):
    return {"row_id": row_id, "frame": frame, "slot": "x_2024", "issuer": issuer, "section": "item_7", "heading": "",
            "text": text, "relationships": relationships, "notes": ""}


PREDICTED = {"r001": [("Apple Inc", "25% revenue"), ("Dell Inc", "11% revenue")], "r002": [("Acme Corp", "30% revenue")]}


def predicted(r):
    return [Candidate(name, "customer", "current", share, name) for name, share in PREDICTED[r["row_id"]] if name in r["text"]]


class LabelsTest(unittest.TestCase):
    def test_parse(self):
        self.assertIsNone(parse("  "))
        self.assertEqual(parse("none"), [])
        [one, two] = parse("Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted ;; unnamed | customer | past | | one customer")
        self.assertEqual((one.counterparty, one.exposure, two.status), ("Apple Inc.", "25% revenue", "past"))
        for bad in ("Apple | buyer | current | | q", "Apple | customer | active | | q", "Apple | customer | current | 1%", "Apple | customer | current | |"):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_page_furniture_inside_a_quote(self):
        from linkgraph.annotation.check_relations import without_furniture
        self.assertIn("whenourdirectsalestoit", without_furniture("whenourdirect48TableofContentssalestoit"))

    def test_compare_reports_disagreements(self):
        mine = [row(relationships="Apple | customer | current | | Apple Inc.")]
        theirs = [row(relationships="Apple | customer | past | | Apple Inc.")]
        self.assertEqual(len(compare(mine, theirs)), 1)
        self.assertEqual(compare(mine, mine), [])


class ScoreTest(unittest.TestCase):
    def test_same_firm(self):
        self.assertTrue(same_firm("SK", "SK hynix Inc."))
        self.assertTrue(same_firm("Apple Inc", "Apple Inc."))
        self.assertFalse(same_firm("Apple", "Applied Materials"))
        self.assertTrue(same_firm("Applied Material", "Applied Materials Inc."))

    def test_precision_and_recall(self):
        rows = [row(relationships="Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted ;; "
                                  "Foxconn | customer | current | | Apple Inc."),
                row("r002", text="Nothing here.", relationships="none"), row("r003")]
        result = score(rows, predicted)["rule_named/customer"]
        self.assertEqual(result["precision"], "1.0/2.0 (50%)")     # Dell is not labelled
        self.assertEqual(result["recall"], "1.0/2.0 (50%)")        # Foxconn is not found
        self.assertEqual((result["status"], result["exposure"]), ("1.0/1.0 (100%)", "1.0/1.0 (100%)"))

    def test_weighted_rows_stand_for_their_stratum(self):
        rows = [row(relationships="Apple Inc. | customer | current | | Apple Inc. accounted"),
                row("r002", text="Sales to Acme Corp. were 30% of revenue.", relationships="none")]
        weighted = score(rows, predicted, {"r001": 1.0, "r002": 9.0})["weighted/all"]
        # Acme is a false positive standing for nine passages; Dell, in r001, for one.
        self.assertEqual(weighted["precision"], "1.0/11.0 (9%)")

    def test_stratum_weights_share_a_frames_pool_over_its_labelled_rows(self):
        from linkgraph.annotation.score_relations import stratum_weights
        plain = "We design and sell integrated circuits through our network of distributors and our own sales force worldwide."
        rows = [row("r001", "random", "none", plain), row("r002", "rules_v2", "none", plain), row("r003", "random", "none", plain)]
        pools = {"random": 100, "rules_v2": 10}
        self.assertEqual(stratum_weights(rows, pools), {"r001": 50.0, "r002": 10.0, "r003": 50.0})

    def test_exposure_key(self):
        from linkgraph.annotation.score_relations import exposure_key
        self.assertEqual(exposure_key("25 % of net revenue"), exposure_key("25.0% revenue"))
        self.assertNotEqual(exposure_key("25% receivables"), exposure_key("25% revenue"))

    def test_sheet_saved_with_a_byte_order_mark(self):
        from linkgraph.annotation.check_relations import read_sheet
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "sheet.csv"
        path.write_bytes("\ufeffrow_id,frame\nr001,random\n".encode("utf-8"))
        self.assertEqual(read_sheet(path)[0]["row_id"], "r001")


class FakeClient:
    provider = "fake"

    def __init__(self, relationships):
        self.relationships, self.calls = relationships, 0

    def turn(self, request, callbacks):
        self.calls += 1
        calls = [] if self.relationships is None else [ToolCall("1", "record_relationships", {"relationships": self.relationships})]
        # As the real adapter does: a reply with a tool call stops for TOOL_CALLS.
        return ModelTurn("", calls, TOOL_CALLS if calls else END, Tokens(input=500, output=80))


class LlmArmTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def test_unsupported_quotes_are_dropped_and_answers_cached(self):
        client = FakeClient([{"counterparty": "Apple Inc.", "role": "customer", "status": "current", "exposure": "25% revenue",
                              "quote": "Apple Inc. accounted for 25%"},
                             {"counterparty": "Samsung", "role": "customer", "status": "current", "exposure": "", "quote": "Samsung bought"}])
        first = llm_arm.run([row()], client, "m", cache=self.cache)
        self.assertEqual(([c["counterparty"] for c in first["predictions"]["r001"]], first["dropped_quotes"]), (["Apple Inc."], 1))
        again = llm_arm.run([row()], client, "m", cache=self.cache)
        self.assertEqual((client.calls, again["requests"]), (1, 0))

    def test_a_reply_cut_off_is_a_failure(self):
        class CutOff(FakeClient):
            def turn(self, request, callbacks):
                self.calls += 1
                return ModelTurn("", [ToolCall("1", "record_relationships", {"relationships": []})], LENGTH, Tokens(input=500, output=80))
        result = llm_arm.run([row()], CutOff([]), "m", cache=self.cache)
        self.assertEqual(result["failed"], 1)

    def test_a_tool_call_cut_off_at_the_length_limit_is_a_failure_and_not_cached(self):
        class CutOffCall(FakeClient):
            def turn(self, request, callbacks):
                self.calls += 1
                return ModelTurn("", [ToolCall("1", "record_relationships", {"relationships": []})], TOOL_CALLS,
                                 Tokens(input=500, output=80), notes={"finish_reason": "length"})
        client = CutOffCall([])
        for _ in range(2):
            self.assertEqual(llm_arm.run([row()], client, "m", cache=self.cache)["failed"], 1)
        self.assertEqual((client.calls, list(self.cache.iterdir())), (2, []))

    def test_failed_replies_are_not_cached(self):
        client = FakeClient(None)
        for _ in range(2):
            failed = llm_arm.run([row()], client, "m", cache=self.cache)
            self.assertEqual((failed["failed"], failed["predictions"]["r001"]), (1, []))
        self.assertEqual(client.calls, 2)

    def test_runs_are_kept_apart_by_sheet(self):
        from unittest import mock
        with mock.patch.object(llm_arm, "PREDICTIONS", self.cache):
            dev = llm_arm.run_path(Path("labels/relations_dev.csv"), "hybrid_v1_openrouter:vendor/model")
            held = llm_arm.run_path(Path("labels/relations_holdout.csv"), "hybrid_v1_openrouter:vendor/model")
        self.assertNotEqual(dev, held)
        self.assertEqual((dev.parent.name, dev.name), ("relations_dev", "hybrid_v1_openrouter_vendor_model.json"))

    def test_dry_run_counts_passages_not_lists(self):
        estimate = llm_arm.dry_run([row(), row("r002", frame="ex21")])
        self.assertEqual(estimate["passages"], 1)
        many = llm_arm.dry_run([row(f"r{i}", text="x" * 2000) for i in range(300)])
        one = llm_arm.fixed_tokens() + llm_arm.estimate_tokens(llm_arm.prompt_text(row(text="x" * 2000)))
        self.assertEqual((many["input_tokens"], many["output_tokens"]), (300 * one, 300 * llm_arm.OUTPUT_GUESS))


class SubsidiaryLinesTest(unittest.TestCase):
    def test_subsidiary_lines(self):
        from linkgraph.extract.subsidiaries import Places
        from linkgraph.extract.subsidiaries import _split as split
        known = Places(["Bermuda", "Japan", "Delaware", "U.S.", "Singapore", "Luxembourg", "Switzerland"])

        def _split(line):
            return split(line, known)
        self.assertEqual(_split("Broadcom Bermuda LP Bermuda"), ("Broadcom Bermuda LP", "Bermuda"))
        self.assertEqual(_split("2. Micron Japan, Ltd.(1) Japan"), ("Micron Japan, Ltd", "Japan"))
        self.assertEqual(_split("UCT Thermal Solutions, Inc. (a Delaware corporation)"), ("UCT Thermal Solutions, Inc", "Delaware"))
        self.assertEqual(_split("NVIDIA International, Inc. Delaware, U.S."), ("NVIDIA International, Inc", "Delaware, U.S."))
        self.assertEqual(_split("Broadcom Singapore Pte Ltd Singapore"), ("Broadcom Singapore Pte Ltd", "Singapore"))
        self.assertEqual(_split("i Applied Materials 2 LLC Luxembourg"), ("Applied Materials 2 LLC", "Luxembourg"))
        self.assertEqual(_split("(a) Atmel Sarl Switzerland"), ("Atmel Sarl", "Switzerland"))


class ResolveTest(unittest.TestCase):
    def test_unique_ambiguous_missing_and_former_names(self):
        import json
        from collections import Counter
        from unittest import mock
        from linkgraph.annotation import resolve_semis
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        names = Path(directory.name)
        (names / "submissions").mkdir()
        (names / "submissions" / "CIK0000000002.json").write_text(json.dumps(
            {"name": "NEW NAME INC", "formerNames": [{"name": "OLD NAME CORP", "from": "2000-01-01", "to": "2015-06-30"}]}))

        def mention(name, first):
            return {"variants": Counter({name: 1}), "roles": {"customer"}, "first_filing": first}
        found = {("apple",): mention("Apple", "2014-01-01"), ("old", "name"): mention("Old Name", "2019-01-01"),
                 ("acme",): mention("Acme", "2014-01-01"), ("foxconn",): mention("Foxconn", "2014-01-01")}
        candidates = {("apple",): {"0000000001", "0000000009"}, ("old", "name"): {"0000000002"}, ("acme",): {"0000000003"}}
        with mock.patch.object(resolve_semis, "NAMES", names):
            rows = {r["mention"]: (r["cik"], r["basis"]) for r in resolve_semis.resolve(found, candidates)}
        self.assertEqual(rows, {"Apple": ("", "several candidates"), "Foxconn": ("", "no candidate"),
                                "Old Name": ("", "name not in use on the filing date"), "Acme": ("0000000003", "unique name")})

    def test_fetch_saves_matched_and_corpus_registrants_histories(self):
        import json
        from unittest import mock
        from linkgraph.annotation import resolve_semis
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        for name, ciks in ((resolve_semis.MANIFEST_NAME, ("0000000010",)),
                           (resolve_semis.ALL_MANIFEST_NAME, ("0000000010", "0000000011"))):
            (root / name).write_text(json.dumps({"slots": {f"s{cik}": {"cik": cik} for cik in ciks}}))
        fetched = []

        def http_get(url, use_cache=True):
            fetched.append(url)
            return b"{}"
        with mock.patch.object(resolve_semis, "ROOT", root), mock.patch.object(resolve_semis, "NAMES", root / "names"), \
                mock.patch.object(resolve_semis.transport, "http_get", http_get), \
                mock.patch.object(resolve_semis, "_candidate_names", lambda: {("acme",): {"0000000003"}, ("apple",): {"1", "2"}}), \
                mock.patch.object(resolve_semis, "mentions", lambda links_name=None: {("acme",): {}, ("apple",): {}}):
            self.assertEqual(resolve_semis.fetch(), 0)
        saved = sorted(p.name for p in (root / "names" / "submissions").iterdir())
        self.assertEqual(saved, ["CIK0000000003.json", "CIK0000000010.json", "CIK0000000011.json"])
        self.assertEqual(len(fetched), 2 + 3)

    def test_fetch_keeps_saved_histories_unless_asked_to_refresh(self):
        import io
        import json
        from contextlib import redirect_stdout
        from unittest import mock
        from linkgraph.annotation import resolve_semis
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        (root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": {"s": {"cik": "0000000010"}}}))
        saved = root / "names" / "submissions" / "CIK0000000010.json"
        saved.parent.mkdir(parents=True)
        saved.write_bytes(b'{"saved": true}')
        fetched = []

        def http_get(url, use_cache=True):
            fetched.append(url)
            return b"{}"
        with mock.patch.object(resolve_semis, "ROOT", root), mock.patch.object(resolve_semis, "NAMES", root / "names"), \
                mock.patch.object(resolve_semis.transport, "http_get", http_get), \
                mock.patch.object(resolve_semis, "_candidate_names", lambda: {}), \
                mock.patch.object(resolve_semis, "mentions", lambda links_name=None: {}), redirect_stdout(io.StringIO()):
            self.assertEqual(resolve_semis.fetch(), 0)
            self.assertEqual((saved.read_bytes(), len(fetched)), (b'{"saved": true}', 2))
            self.assertEqual(resolve_semis.main(["--fetch", "--refresh"]), 0)
        self.assertEqual((saved.read_bytes(), len(fetched)), (b"{}", 2 + 3))


class SupplyScoresTest(unittest.TestCase):
    def test_named_customers_and_suppliers_only(self):
        from linkgraph.annotation.score_relations import supply_scores
        rows = [row(relationships="Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted ;; "
                                  "TSMC | supplier | past | | TSMC ;; Acme | partner | current | | Acme ;; unnamed | customer | current | | one"),
                row("r002", relationships="none"), row("r003", frame="ex21", relationships="subsidiaries | subsidiary | current | | 4"),
                row("r004")]
        predicted = {"r001": [Candidate("Apple", "customer", "current", "25%", "q"), Candidate("Apple Inc", "customer", "current", "", "q"),
                              Candidate("TSMC", "supplier", "current", "", "q"), Candidate("Acme", "partner", "current", "", "q")],
                     "r002": [Candidate("Dell", "customer", "current", "", "q")], "r004": [Candidate("Sony", "customer", "current", "", "q")]}
        result = supply_scores(rows, lambda r: predicted.get(r["row_id"], []), {"r001": 1.0, "r002": 3.0})
        plain, weighted = result["unweighted"], result["weighted"]
        # The second Apple and Dell are false positives; the partner counts only toward all roles; r004 is unlabelled.
        self.assertEqual((plain["true_positive"], plain["predicted"], plain["found"], plain["gold"]), (2, 4, 2, 2))
        self.assertEqual((plain["status"], plain["exposure"], plain["all_roles_recall"]), (0.5, 1.0, 1.0))
        self.assertEqual((weighted["precision"], weighted["recall"]), (2 / 6, 1.0))
        self.assertNotIn("weighted", supply_scores(rows, lambda r: [], None))
        self.assertIsNone(supply_scores(rows, lambda r: [])["unweighted"]["precision"])


if __name__ == "__main__":
    unittest.main()
