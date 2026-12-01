"""The semantic check with a stand-in model: verdicts kept, dropped or corrected, batching, failures, budget and cache."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from linkgraph.extract import verify
from linkgraph.llm.model import END, PROFILES, TOOL_CALLS, ModelTurn, Tokens, ToolCall, cost_usd

APPLE = "In fiscal 2024, Apple Inc. accounted for 25% of net revenue."
SONY = "Sales to Sony were 12% of revenue until the agreement was terminated in 2023."


def row(row_id, text, frame="rule_named", relationships=""):
    return {"row_id": row_id, "frame": frame, "slot": "x_2024", "issuer": "Example Corp", "section": "item_7", "heading": "",
            "text": text, "relationships": relationships, "notes": ""}


def claim(counterparty, status="current", role="customer", quote=""):
    return {"counterparty": counterparty, "role": role, "status": status, "exposure": "", "quote": quote or counterparty}


class FakeClient:
    """Answers from the request's text: `judge(passage_text, claim)` gives each claim's verdict, or `verdicts` is sent as is."""
    provider = "fake"

    def __init__(self, judge=None, verdicts=None, no_call=False, stop=TOOL_CALLS, finish="tool_calls"):
        self.judge, self.verdicts, self.no_call, self.requests = judge, verdicts, no_call, []
        self.stop, self.finish = stop, finish

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        self.requests.append(text)
        if self.no_call:
            return ModelTurn("I think they are all fine.", [], END, Tokens(input=500, output=20))
        verdicts = self.verdicts
        if verdicts is None:
            verdicts = []
            for number, passage in reversed(list(enumerate(re.split(r"(?m)^\[\d+\] ", text)[1:], 1))):
                for line in re.findall(r"(?m)^claim (\d+): (.*)$", passage):
                    verdicts.append({"passage": number, "claim": int(line[0]), "reason": "r",
                                     **self.judge(passage, json.loads(line[1]))})
        return ModelTurn("", [ToolCall("1", "record_verdicts", {"verdicts": verdicts})], self.stop, Tokens(input=500, output=80),
                         notes={"finish_reason": self.finish})


def truthful(passage, c):
    if c["counterparty"] not in passage.split("Claims:")[0]:
        return {"verdict": "not_stated", "flow": "not_stated", "kind": "company"}
    if c["counterparty"] == "Sony" and c["status"] != "terminated":
        return {"verdict": "wrong_status", "corrected_status": "terminated", "flow": "issuer_to_counterparty", "kind": "company"}
    if c["role"] != "customer":
        return {"verdict": "wrong_role", "corrected_role": "customer", "flow": "issuer_to_counterparty", "kind": "company"}
    return {"verdict": "supported", "flow": "issuer_to_counterparty", "kind": "company"}


class VerifyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        self.price = PROFILES["claude-haiku-5-5"]
        self.rows = [row("r001", APPLE), row("r002", SONY), row("r003", "No customer above 10%.")]
        self.predictions = {"r001": [claim("Apple Inc."), claim("Apple Inc.", role="supplier"), claim("Dell Inc.")],
                            "r002": [claim("Sony")], "r003": []}

    def run_verify(self, client, budget=1.0, **kw):
        return verify.verify(self.rows, self.predictions, client, "m", self.price, budget, self.cache, **kw)

    def test_kept_dropped_and_corrected(self):
        result = self.run_verify(FakeClient(truthful))
        # The supplier claim, corrected, is the customer claim already kept, so it is kept once.
        self.assertEqual(result["predictions"]["r001"], [claim("Apple Inc.")])
        self.assertEqual(result["predictions"]["r002"], [claim("Sony", status="terminated")])
        self.assertEqual(result["predictions"]["r003"], [])
        self.assertEqual([v["verdict"] for v in result["verdicts"]["r001"]], ["supported", "wrong_role", "not_stated"])
        self.assertEqual((result["requests"], result["failed"], result["unverified"]), (1, 0, 0))

    def test_wrong_counterparty_is_dropped(self):
        result = self.run_verify(FakeClient(lambda p, c: {"verdict": "wrong_counterparty"}))
        self.assertEqual(sum(map(len, result["predictions"].values())), 0)

    def test_claims_are_tagged_to_their_passage(self):
        # Passage 2 (Sony) is answered before passage 1, and only by its numbers can the verdicts find their claims.
        client = FakeClient(truthful)
        result = self.run_verify(client)
        self.assertEqual(len(client.requests), 1)
        self.assertIn("[2] Issuer: Example Corp", client.requests[0])
        self.assertEqual([v["verdict"] for v in result["verdicts"]["r002"]], ["wrong_status"])
        self.assertEqual(result["verdicts"]["r002"][0]["corrected_status"], "terminated")

    def test_one_passage_a_request(self):
        client = FakeClient(truthful)
        self.assertEqual(self.run_verify(client, size=1)["requests"], 2)
        self.assertNotIn("[2]", client.requests[0])

    def test_labels_are_never_sent(self):
        self.rows[0]["relationships"], self.rows[0]["notes"] = "SECRET LABEL", "SECRET NOTE"
        client = FakeClient(truthful)
        self.run_verify(client)
        self.assertNotIn("SECRET", client.requests[0])

    def test_reply_without_the_tool_call_is_not_cached(self):
        client = FakeClient(no_call=True)
        result = self.run_verify(client)
        self.assertEqual((result["failed"], sum(map(len, result["predictions"].values()))), (4, 0))
        self.assertEqual(list(self.cache.iterdir()), [])
        client.no_call, client.judge = False, truthful
        again = self.run_verify(client)
        self.assertEqual((len(client.requests), again["failed"], again["predictions"]["r001"]), (2, 0, [claim("Apple Inc.")]))

    def test_a_reply_cut_off_at_the_output_limit_is_not_cached(self):
        result = self.run_verify(FakeClient(truthful, stop=TOOL_CALLS, finish="length"))
        self.assertEqual((result["failed"], list(self.cache.iterdir())), (4, []))
        self.assertEqual(self.run_verify(FakeClient(truthful, stop=END, finish="stop"))["failed"], 0)

    def test_malformed_verdicts_are_failures(self):
        verdicts = [{"passage": 1, "claim": 1, "verdict": "supported", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 2, "verdict": "probably", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},                    # not a verdict
                    {"passage": 1, "claim": 3, "verdict": "supported", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 3, "verdict": "not_stated", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},                  # contradicted
                    {"passage": 2, "claim": 1, "verdict": "wrong_status", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},               # no correction
                    {"passage": True, "claim": 1, "verdict": "supported", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},               # not a number
                    {"passage": 9, "claim": 1, "verdict": "supported", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"}]                  # no such passage
        result = self.run_verify(FakeClient(verdicts=verdicts))
        self.assertEqual(result["predictions"]["r001"], [claim("Apple Inc.")])
        self.assertEqual(result["predictions"]["r002"], [])
        self.assertEqual([v["verdict"] for v in result["verdicts"]["r001"]], ["supported", "failed", "failed"])
        self.assertEqual(result["failed"], 3)
        # Only a passage whose every claim got a valid verdict is cached: here none.
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_a_role_rejected_without_another_role_is_a_failure(self):
        # A distributor called "not a customer" has no other role to give: the claim stays unjudged, not dropped.
        verdicts = [{"passage": 1, "claim": 1, "verdict": "wrong_role", "flow": "issuer_to_counterparty", "kind": "company", "reason": "a distributor, not a customer"},
                    {"passage": 1, "claim": 2, "verdict": "wrong_role", "corrected_role": "supplier", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 3, "verdict": "wrong_role", "corrected_role": "supplier", "flow": "counterparty_to_issuer", "kind": "company", "reason": "r"}]
        self.predictions = {"r001": [claim("Arrow"), claim("Apple Inc.", role="supplier"), claim("TSMC")]}
        result = self.run_verify(FakeClient(verdicts=verdicts))
        self.assertEqual([v["verdict"] for v in result["verdicts"]["r001"]], ["failed", "failed", "wrong_role"])
        self.assertEqual(result["predictions"]["r001"], [claim("TSMC", role="supplier")])
        self.assertEqual(result["verdicts"]["r001"][2]["corrected_role"], "supplier")

    def test_a_supply_role_against_its_own_flow_is_a_failure(self):
        to_us, to_them = "counterparty_to_issuer", "issuer_to_counterparty"
        verdicts = [{"passage": 1, "claim": 1, "verdict": "wrong_role", "corrected_role": "supplier", "flow": to_them, "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 2, "verdict": "supported", "flow": to_us, "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 3, "verdict": "wrong_role", "corrected_role": "supplier", "flow": "not_stated", "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 4, "verdict": "wrong_role", "corrected_role": "supplier", "flow": to_us, "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 5, "verdict": "wrong_role", "corrected_role": "partner", "flow": "not_stated", "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 6, "verdict": "not_stated", "flow": to_us, "kind": "company", "reason": "r"},
                    {"passage": 1, "claim": 7, "verdict": "supported", "reason": "r"}]
        # 1: a distributor the passage sells to, called a supplier. 2: a customer the passage buys from, left standing.
        # 3: customer and supplier swapped with no flow stated. 7: no flow given.
        self.predictions = {"r001": [claim(name) for name in ("Avnet", "Apple Inc.", "Arrow", "TSMC", "Sony", "Dell Inc.", "HP")]}
        result = self.run_verify(FakeClient(verdicts=verdicts))
        self.assertEqual([v["verdict"] for v in result["verdicts"]["r001"]],
                         ["failed", "failed", "failed", "wrong_role", "wrong_role", "not_stated", "failed"])
        self.assertEqual(result["verdicts"]["r001"][3]["flow"], to_us)

    def test_a_counterparty_that_is_not_a_company_is_dropped_whatever_its_verdict(self):
        verdicts = [{"passage": 1, "claim": 1, "verdict": "supported", "flow": "not_stated", "kind": "not_a_company", "reason": "r"},
                    {"passage": 1, "claim": 2, "verdict": "supported", "flow": "issuer_to_counterparty", "kind": "unnamed_company",
                     "reason": "r"},
                    {"passage": 1, "claim": 3, "verdict": "supported", "flow": "issuer_to_counterparty", "reason": "r"}]
        self.predictions = {"r001": [claim("Stanford University", role="partner"), claim("Customer A"), claim("Apple Inc.")]}
        result = self.run_verify(FakeClient(verdicts=verdicts))
        self.assertEqual([v["kind"] for v in result["verdicts"]["r001"][:2]], ["not_a_company", "unnamed_company"])
        self.assertEqual(result["verdicts"]["r001"][2]["verdict"], "failed")    # no kind given
        self.assertEqual(result["predictions"]["r001"], [claim("Customer A")])

    def test_status_corrected_to_itself_is_a_failure(self):
        verdicts = [{"passage": 1, "claim": 1, "verdict": "wrong_status", "corrected_status": "current", "flow": "issuer_to_counterparty", "kind": "company", "reason": "r"}]
        self.predictions = {"r001": [claim("Apple Inc.")]}
        self.assertEqual(self.run_verify(FakeClient(verdicts=verdicts))["failed"], 1)

    def test_cache_hit_makes_no_request(self):
        client = FakeClient(truthful)
        first = self.run_verify(client)
        again = self.run_verify(client, budget=0.0)
        self.assertEqual((len(client.requests), again["requests"], again["spent_usd"]), (1, 0, 0.0))
        self.assertEqual(again["predictions"], first["predictions"])
        self.assertEqual(again["verdicts"], first["verdicts"])

    def test_budget_stop(self):
        client = FakeClient(truthful)
        result = self.run_verify(client, budget=0.0)
        self.assertEqual((len(client.requests), result["requests"], result["unverified"]), (0, 0, 4))
        self.assertEqual(sum(map(len, result["predictions"].values())), 0)
        self.assertEqual({v["verdict"] for v in result["verdicts"]["r001"]}, {"unverified"})

    def test_rows_without_claims_cost_nothing(self):
        self.predictions = {"r003": []}
        client = FakeClient(truthful)
        result = self.run_verify(client)
        self.assertEqual((len(client.requests), result["claims"], result["predictions"]["r003"]), (0, 0, []))

    def test_unpriced_model_needs_a_stand_in(self):
        from linkgraph.llm.model import resolve
        _, model, profile = resolve("openrouter:vendor/some-model")
        with self.assertRaises(SystemExit):
            verify.verify(self.rows, self.predictions, FakeClient(truthful), model, profile, 1.0, self.cache)

    def test_output_scores_as_a_predictions_file(self):
        from linkgraph.annotation.score_relations import saved_predictor, score
        self.rows[0]["relationships"] = "Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted for 25%"
        result = self.run_verify(FakeClient(truthful))
        path = self.cache / "out.json"
        path.write_text(json.dumps({"predictions": result["predictions"], "verdicts": result["verdicts"]}))
        self.assertTrue(score(self.rows, saved_predictor(path))["rule_named/customer"]["precision"].endswith("(100%)"))

    def test_dry_run_costs_each_request_alone(self):
        rows = [row(f"r{i:03}", "x" * 4000) for i in range(300)]
        predictions = {r["row_id"]: [claim("Acme Corp")] for r in rows}
        estimate = verify.dry_run(rows, predictions)
        self.assertEqual((estimate["passages"], estimate["claims"], estimate["requests"]), (300, 300, 30))
        self.assertGreater(estimate["input_tokens"], 100_000)
        expected = sum(cost_usd(self.price, Tokens(input=verify.fixed_tokens() + verify.llm_arm.estimate_tokens(verify.batch_text(b)),
                                                   output=verify.OUTPUT_PER_CLAIM * len(b)))
                       for b in verify.batches(verify.claims_for(rows, predictions)))
        self.assertAlmostEqual(estimate["cost_usd"]["claude-haiku-5-5"], expected, places=4)
        aggregated = cost_usd(self.price, Tokens(input=estimate["input_tokens"], output=estimate["output_tokens"]))
        self.assertLess(estimate["cost_usd"]["claude-haiku-5-5"], aggregated)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_batches_cap_claims(self):
        work = [(row(f"r{i}", APPLE), [claim("Apple Inc.")] * n) for i, n in enumerate([30, 10, 50, 1, 2])]
        self.assertEqual([len(b) for b in verify.batches(work)], [2, 1, 2])
        self.assertEqual([len(b) for b in verify.batches(work, size=1)], [1] * 5)


class MainTest(unittest.TestCase):
    def test_writes_the_verified_run_beside_the_sheet_runs(self):
        from unittest import mock
        from linkgraph.extract import llm_arm
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        sheet, source = root / "relations_holdout.csv", root / "hybrid_x.json"
        sheet.write_text("row_id,frame,slot,issuer,section,heading,text,relationships,notes\n"
                         f'h001,rule_named,x_2024,Example Corp,item_7,,"{APPLE}",,\n', encoding="utf-8")
        source.write_text(json.dumps({"predictions": {"h001": [claim("Apple Inc."), claim("Dell Inc.")]}}))
        with mock.patch.object(llm_arm, "PREDICTIONS", root / "runs"), mock.patch.object(llm_arm, "CACHE", root / "cache"), \
                mock.patch.object(llm_arm, "client_for", lambda spec: (FakeClient(truthful), "m", PROFILES["claude-haiku-5-5"])), \
                mock.patch("sys.stdout"):
            verify.main([str(sheet), "--predictions", str(source), "--model", "m", "--budget", "1"])
        from linkgraph.extract import arm_tags
        name = f"hybrid_x_m_{arm_tags.tag('verify')}.verified.json"     # the source, the model, then the code
        saved = json.loads((root / "runs" / "relations_holdout" / name).read_text())
        self.assertEqual(saved["predictions"], {"h001": [claim("Apple Inc.")]})
        self.assertEqual([v["verdict"] for v in saved["verdicts"]["h001"]], ["supported", "not_stated"])


if __name__ == "__main__":
    unittest.main()
