"""Relationship labels, the rules arm, scoring, and the LLM arm with a stand-in model."""

import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation.check_relations import compare, parse
from linkgraph.annotation.score_relations import same_firm, score
from linkgraph.extract import llm_arm, rules
from linkgraph.llm.model import END, LENGTH, TOOL_CALLS, ModelTurn, Tokens, ToolCall

PASSAGE = "In fiscal 2024, Apple Inc. accounted for 25% of net revenue. Sales to Dell Inc. were 11% of revenue."


def row(row_id="r001", frame="rule_named", relationships="", text=PASSAGE, issuer="Example Corp"):
    return {"row_id": row_id, "frame": frame, "slot": "x_2024", "issuer": issuer, "section": "item_7", "heading": "",
            "text": text, "relationships": relationships, "notes": ""}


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


class RulesTest(unittest.TestCase):
    def names(self, text, issuer="Example Corp"):
        return {(c.counterparty, c.role) for c in rules.extract(text, issuer)}

    def test_customer_forms(self):
        self.assertEqual(self.names(PASSAGE), {("Apple Inc", "customer"), ("Dell Inc", "customer")})
        self.assertIn(("Arrow", "customer"), self.names("Arrow worldwide accounted for 31% of net revenues."))
        listed = self.names("Customers accounting for greater than 10% of total revenues in fiscal year 2019 included "
                            "Micron Technology, Inc.; Samsung Electronics Company, Ltd.; and Toshiba, Inc.")
        self.assertTrue({("Micron Technology", "customer"), ("Samsung Electronics Company", "customer")} <= listed)

    def test_supplier_and_exclusions(self):
        self.assertEqual(self.names("We rely on Taiwan Semiconductor Manufacturing Company Limited to make our wafers."),
                         {("Taiwan Semiconductor Manufacturing Company Limited", "supplier")})
        self.assertEqual(self.names("Sales to customers in South Korea and Taiwan accounted for 40% of revenue."), set())
        self.assertEqual(self.names("Sales to Example subsidiaries were 5% of revenue.", "Example Corp"), set())

    def test_quote_is_the_sentence(self):
        [apple] = [c for c in rules.extract(PASSAGE) if c.counterparty.startswith("Apple")]
        self.assertEqual((apple.quote, apple.exposure), ("In fiscal 2024, Apple Inc. accounted for 25% of net revenue.", "25% revenue"))


class ScoreTest(unittest.TestCase):
    def test_same_firm(self):
        self.assertTrue(same_firm("SK", "SK hynix Inc."))
        self.assertTrue(same_firm("Apple Inc", "Apple Inc."))
        self.assertFalse(same_firm("Apple", "Applied Materials"))

    def test_precision_and_recall(self):
        rows = [row(relationships="Apple Inc. | customer | current | 25% revenue | Apple Inc. accounted ;; "
                                  "Foxconn | customer | current | | Apple Inc."),
                row("r002", text="Nothing here.", relationships="none"), row("r003")]
        result = score(rows, lambda r: rules.extract(r["text"]))["rule_named/customer"]
        self.assertEqual(result["precision"], "1.0/2.0 (50%)")     # Dell is not labelled
        self.assertEqual(result["recall"], "1.0/2.0 (50%)")        # Foxconn is not found
        self.assertEqual((result["status"], result["exposure"]), ("1.0/1.0 (100%)", "1.0/1.0 (100%)"))

    def test_weighted_rows_stand_for_their_stratum(self):
        rows = [row(relationships="Apple Inc. | customer | current | | Apple Inc. accounted"),
                row("r002", text="Sales to Acme Corp. were 30% of revenue.", relationships="none")]
        weighted = score(rows, lambda r: rules.extract(r["text"]), {"r001": 1.0, "r002": 9.0})["weighted/all"]
        # Acme is a false positive standing for nine passages; Dell, in r001, for one.
        self.assertEqual(weighted["precision"], "1.0/11.0 (9%)")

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
        self.profile = llm_arm.PROFILES["claude-haiku-5-5"]

    def test_unsupported_quotes_are_dropped_and_answers_cached(self):
        client = FakeClient([{"counterparty": "Apple Inc.", "role": "customer", "status": "current", "exposure": "25% revenue",
                              "quote": "Apple Inc. accounted for 25%"},
                             {"counterparty": "Samsung", "role": "customer", "status": "current", "exposure": "", "quote": "Samsung bought"}])
        first = llm_arm.run([row()], client, "m", self.profile, budget=1.0, cache=self.cache)
        self.assertEqual(([c["counterparty"] for c in first["predictions"]["r001"]], first["dropped_quotes"]), (["Apple Inc."], 1))
        again = llm_arm.run([row()], client, "m", self.profile, budget=0.0, cache=self.cache)
        self.assertEqual((client.calls, again["requests"]), (1, 0))

    def test_a_reply_cut_off_is_a_failure(self):
        class CutOff(FakeClient):
            def turn(self, request, callbacks):
                self.calls += 1
                return ModelTurn("", [ToolCall("1", "record_relationships", {"relationships": []})], LENGTH, Tokens(input=500, output=80))
        result = llm_arm.run([row()], CutOff([]), "m", self.profile, budget=1.0, cache=self.cache)
        self.assertEqual(result["failed"], 1)

    def test_budget_and_failed_replies_are_not_cached(self):
        client = FakeClient(None)
        for _ in range(2):
            failed = llm_arm.run([row()], client, "m", self.profile, budget=1.0, cache=self.cache)
            self.assertEqual((failed["failed"], failed["predictions"]["r001"]), (1, []))
        self.assertEqual(client.calls, 2)
        client = FakeClient([])
        stopped = llm_arm.run([row("r009", text="Other text.")], client, "m", self.profile, budget=0.0, cache=self.cache)
        self.assertEqual((client.calls, stopped["requests"]), (0, 0))

    def test_a_routed_model_runs_with_stand_in_prices(self):
        from linkgraph.llm.model import resolve
        provider, model, profile = resolve("openrouter:vendor/some-model")
        self.assertFalse(profile.priced)
        with self.assertRaises(SystemExit):
            llm_arm.run([row()], FakeClient([]), model, profile, budget=1.0, cache=self.cache)
        result = llm_arm.run([row()], FakeClient([]), model, llm_arm.PROFILES["claude-haiku-5-5"], budget=1.0, cache=self.cache)
        self.assertEqual((result["requests"], result["failed"]), (1, 0))

    def test_dry_run_counts_passages_not_lists(self):
        estimate = llm_arm.dry_run([row(), row("r002", frame="ex21")])
        self.assertEqual(estimate["passages"], 1)
        # Many passages together pass Haiku's long-prompt threshold, but each request stays at the base rate.
        from linkgraph.llm.model import Tokens, cost_usd
        many = llm_arm.dry_run([row(f"r{i}", text="x" * 2000) for i in range(300)])
        one = Tokens(input=llm_arm.fixed_tokens() + llm_arm.estimate_tokens(llm_arm.prompt_text(row(text="x" * 2000))),
                     output=llm_arm.OUTPUT_GUESS)
        self.assertGreater(many["input_tokens"], 100_000)
        self.assertAlmostEqual(many["cost_usd"]["claude-haiku-5-5"], 300 * cost_usd(self.profile, one), places=3)
        self.assertGreater(estimate["cost_usd"]["claude-sonnet-5-5"], estimate["cost_usd"]["claude-haiku-5-5"])


class TablesAndListsTest(unittest.TestCase):
    INTRO = "The following table shows customers that accounted for 10% or more of net sales in each fiscal year:"

    def test_customer_table_rows(self):
        rows = ["Samsung Electronics Co., Ltd. * 13 % 23 %", "Applied Materials, Inc. (1) 35 % 38 %", "Customer A 19 % 23 %",
                "Total 81 % 71 %", "* Less than 10%", "Customer:"]
        found = {c.counterparty: c.exposure for c in rules.extract_table(rows, self.INTRO)}
        self.assertEqual(found, {"Samsung Electronics Co": "13% revenue", "Applied Materials": "35% revenue"})

    def test_only_tables_introduced_as_customers(self):
        self.assertEqual(rules.extract_table(["Korea $ 1,435 16 %", "Acme Corp 12 %"],
                                             "The following table presents net sales by region, for regions above 10 percent:"), [])

    def test_lower_case_name_before_a_legal_suffix(self):
        names = [c.counterparty for c in rules.extract("Customers accounting for greater than 10% of revenues in 2019 included "
                                                       "Micron Technology, Inc.; SK hynix Inc.; and Toshiba, Inc.")]
        self.assertEqual(names, ["Micron Technology", "SK hynix Inc", "Toshiba"])

    def test_subsidiary_lines(self):
        from linkgraph.extract.subsidiaries import _split
        self.assertEqual(_split("Broadcom Bermuda LP Bermuda"), ("Broadcom Bermuda LP", "Bermuda"))
        self.assertEqual(_split("2. Micron Japan, Ltd.(1) Japan"), ("Micron Japan, Ltd", "Japan"))
        self.assertEqual(_split("UCT Thermal Solutions, Inc. (a Delaware corporation)"), ("UCT Thermal Solutions, Inc", "Delaware"))
        self.assertEqual(_split("NVIDIA International, Inc. Delaware, U.S."), ("NVIDIA International, Inc", "Delaware, U.S."))
        self.assertEqual(_split("Broadcom Singapore Pte Ltd Singapore"), ("Broadcom Singapore Pte Ltd", "Singapore"))
        self.assertEqual(_split("i Applied Materials 2 LLC Luxembourg"), ("Applied Materials 2 LLC", "Luxembourg"))
        self.assertEqual(_split("(a) Atmel Sarl Switzerland"), ("Atmel Sarl", "Switzerland"))


class PatternTest(unittest.TestCase):
    def found(self, text, issuer="Example Corp"):
        return {(c.counterparty, c.role) for c in rules.extract(text, issuer)}

    def test_distributors(self):
        self.assertEqual(self.found("Revenue generated through Avnet Inc. and Weikeng Industrial Co. Ltd, two of our distributors, "
                                    "accounted for 13% and 11%, respectively."),
                         {("Avnet Inc", "customer"), ("Weikeng Industrial Co. Ltd", "customer")})
        self.assertIn(("Avnet Electronics", "customer"),
                      self.found("Our primary distributor is Avnet Electronics which accounted for 17% of our revenues."))

    def test_names_around_asides(self):
        self.assertEqual(self.found("Two customers\u2014Foxconn Technology Group (together with its affiliates and other suppliers "
                                    "to a large OEM for use in many applications) and Samsung Electronics\u2014each constituted more "
                                    "than ten percent of our net revenue."),
                         {("Foxconn Technology Group", "customer"), ("Samsung Electronics", "customer")})
        self.assertIn(("Apple", "customer"),
                      self.found("In fiscal 2019, Apple, through sales to multiple distributors and contract manufacturers, in the "
                                 "aggregate accounted for 51% of net revenue."))
        self.assertEqual(self.found("We had three contract manufacturers, Hongfujin Precision, Pegatron, and Foxconn who represented "
                                    "22 percent, 19 percent, and 11 percent of receivables."),
                         {("Hongfujin Precision", "customer"), ("Pegatron", "customer"), ("Foxconn", "customer")})

    def test_suppliers(self):
        self.assertEqual(self.found("We also have foundry arrangements with Taiwan Semiconductor Manufacturing Company for graphics."),
                         {("Taiwan Semiconductor Manufacturing Company", "supplier")})
        self.assertEqual(self.found("For 2014, we purchased $2.68 billion of DRAM products from Inotera and our supply from Inotera "
                                    "accounted for 38% of our DRAM production."), {("Inotera", "supplier")})

    def test_a_reporting_period_is_not_a_termination(self):
        [link] = rules.extract("Sales to Microsoft accounted for 12% of net revenue for the year ended December 29, 2018.")
        self.assertEqual(link.status, "current")
        [ended] = rules.extract("Sales to FEI were 11% of revenue until our relationship with FEI was terminated.")
        self.assertEqual(ended.status, "terminated")

    def test_a_name_inside_a_longer_one_is_dropped(self):
        self.assertEqual(self.found("We believe our aggregate sales to Cisco Systems Inc., when our direct sales to it are combined "
                                    "with indirect sales, accounted for more than 10% of our net revenue."),
                         {("Cisco Systems Inc", "customer")})


class HybridTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)

    def test_routing(self):
        from linkgraph.extract import hybrid
        self.assertFalse(hybrid.routed("Our customers value quality.", []))
        self.assertTrue(hybrid.routed("One customer accounted for 17% of revenue.", []))
        named = rules.extract(PASSAGE)
        self.assertFalse(hybrid.routed(PASSAGE, named))
        self.assertTrue(hybrid.routed(PASSAGE + " We previously sold to Sony; that customer agreement was terminated.", named))
        partial = "Sales to Apple Inc. and Lam Research Corporation, our customers, were 30% of revenue."
        self.assertTrue(hybrid.routed(partial, [c for c in rules.extract(partial) if c.counterparty.startswith("Apple")]))
        supply = "Our wafers are made by Tower Semiconductor Ltd. under a foundry agreement."
        self.assertTrue(hybrid.routed(supply, rules.extract(supply)))
        self.assertFalse(hybrid.routed("Our Wireless Products group grew.", []))

    def test_batches_number_their_passages(self):
        from linkgraph.extract import hybrid
        unsettled = row("r001", text="One customer accounted for 17% of revenue.")
        terminated = row("r002", text="Sales to Sony were 12% of revenue until the customer agreement was terminated.")
        settled = row("r003")
        client = FakeClient([{"passage": 2, "counterparty": "Sony", "role": "customer", "status": "terminated", "exposure": "12% revenue",
                              "quote": "Sales to Sony were 12% of revenue"},
                             {"passage": 1, "counterparty": "Sony", "role": "customer", "status": "current", "exposure": "",
                              "quote": "Sales to Sony were 12%"}])
        result = hybrid.run([unsettled, terminated, settled], client, "m", llm_arm.PROFILES["claude-haiku-5-5"], 1.0, self.cache)
        self.assertEqual((result["routed"], result["requests"], client.calls, result["dropped_quotes"]), (2, 1, 1, 1))
        self.assertEqual([c["status"] for c in result["predictions"]["r002"]], ["terminated"])
        self.assertEqual(result["predictions"]["r001"], [])
        self.assertEqual({c["counterparty"] for c in result["predictions"]["r003"]}, {"Apple Inc", "Dell Inc"})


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


if __name__ == "__main__":
    unittest.main()
