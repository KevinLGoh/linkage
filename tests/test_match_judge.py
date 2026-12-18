"""Whether the registrant a name resolved to is the company the filing means, on a built graph with a stand-in model."""

import contextlib
import io
import unittest
from datetime import date

from linkgraph.annotation import match_judge, wave_roster
from linkgraph.llm.model import TOOL_CALLS, ModelTurn, Tokens, ToolCall
from linkgraph.research import securities
from linkgraph.store.temporal import Provenance
from linkgraph.store.view import registrants_of
from tests.test_research_securities import GraphFixture, at, history

ATLAS, DELL = "0000000007", "0000000008"


class Client:
    """Reads `meant` for a match whose input holds a key of it and the registrant's own name otherwise; `confirms` is the
    verdict of the comparison."""
    provider = "fake"

    def __init__(self, meant=(), call=True, verdict="different", confirms="different"):
        self.meant, self.call, self.verdict, self.confirms, self.compared = dict(meant), call, verdict, confirms, []

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        if request.tools[0]["name"] == "record_comparison":
            self.compared.append(text)
            answer = {"reason": "a chip partner", "verdict": self.confirms}
        else:
            meant = next((m for part, m in self.meant.items() if part in text), None)
            own = "ATLAS CORP, shipping" if "ATLAS CORP" in text else "Dell Inc., computers"
            answer = {"company_meant": meant or own, "reason": "r", "verdict": self.verdict if meant else "same"}
        calls = [ToolCall("1", request.tools[0]["name"], answer)] if self.call else []
        return ModelTurn("", calls, TOOL_CALLS, Tokens(input=400, output=20))


CHIPS = {"Transportation": "Atlas, a chip maker"}


class MatchTest(GraphFixture):
    def setUp(self):
        super().setUp()
        self.sec([("ATLAS CORP", ATLAS), ("DELL INC", DELL)])
        self.save(ATLAS, {**history("ATLAS CORP", [("10-K", "2010-02-01"), ("10-K", "2024-02-01")]),
                          "sicDescription": "Deep Sea Foreign Transportation of Freight"})
        self.save(DELL, history("DELL INC", [("10-K", "2010-02-01"), ("10-K", "2024-02-01")]))

    def says(self, slot, filed, written, quote, node="name:atlas", filer="diodes", status="current"):
        if not self.store.db.execute("SELECT 1 FROM documents WHERE id = ?", (slot,)).fetchone():
            self.store.document(slot, at(filed), at(filed), at(filed), False)
        self.store.assert_(self.store.relationship(f"business:{filer}", node, "supplies_to"), slot, "asserts", quote,
                           provenance=Provenance(role="partner", source_status=status, raw_issuer=filer.title(),
                                                 raw_counterparty=written))
        self.store.db.commit()

    def found(self):
        return securities.resolved_mentions(securities.name_nodes(self.store))

    def asked(self, client):
        return match_judge.ask(match_judge.matches(self.store, self.found()), client, "m")

    def mapped(self, node, day):
        with contextlib.redirect_stderr(io.StringIO()) as self.errors:
            store, registrants = securities.load(self.db)
        self.addCleanup(store.db.close)
        return registrants.security_of(node, day)

    def test_a_refused_match_abstains_everywhere_the_matches_are_read(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Keylink and Atlas")
        self.says("nvidia_2015", "2015-03-01", "Dell Inc.", "sold to Dell", "name:dell", "nvidia")
        self.assertEqual(self.mapped("name:atlas", date(2015, 6, 30)), f"cik:{ATLAS}")
        self.assertIn("2 registrant match(es) have not been checked", self.errors.getvalue())
        client = Client(CHIPS)
        self.assertEqual(self.asked(client).requests, 3)
        self.assertEqual(client.compared, ['A: Atlas, a chip maker\nA was written as "Atlas"\nB:\nNames: ATLAS CORP (unknown to '
                                           "now)\nIndustry: Deep Sea Foreign Transportation of Freight"])
        self.assertIsNone(self.mapped("name:atlas", date(2015, 6, 30)))
        self.assertEqual(self.mapped("name:dell", date(2015, 6, 30)), f"cik:{DELL}")
        self.assertEqual(self.errors.getvalue(), "")
        self.assertEqual(registrants_of(self.store)(at("2015-06-30")), {"name:dell": f"cik:{DELL}"})
        available = {node: {seen[0][0]: {"1"}} for node, seen in securities.name_nodes(self.store).items()}
        owners = {(node, when): filers for node, dated in available.items() for when, filers in dated.items()}
        wave = wave_roster.select_wave(self.db, securities.name_nodes(self.store), owners, set())
        self.assertEqual([row["cik"] for row in wave], [DELL])

    def test_the_question_gives_the_name_as_written_its_passages_and_the_registrants_industry(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Keylink\n and Atlas")
        (match,) = match_judge.matches(self.store, self.found())
        self.assertEqual(match.text.splitlines(), [
            "Filer: Diodes", "Name in the filing: Atlas", "Filing date: 2015-02-01", "Passages:",
            "- (partner) relationships with Keylink and Atlas", "SEC record:", "Names: ATLAS CORP (unknown to now)",
            "Industry: Deep Sea Foreign Transportation of Freight"])

    def test_a_later_filing_asks_nothing_new_and_a_later_spelling_never_changes_an_earlier_date(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        self.asked(Client())
        self.says("diodes_2016", "2016-02-01", "Atlas", "still relationships with Atlas")
        again = Client()
        self.assertEqual(self.asked(again).requests, 0)
        self.says("diodes_2017", "2017-02-01", "Atlas Research Group", "bought Atlas Research Group")
        self.assertEqual(self.asked(Client({"Research Group": "Atlas Research Group"})).requests, 2)
        self.assertEqual(self.mapped("name:atlas", date(2016, 12, 31)), f"cik:{ATLAS}")
        self.assertIsNone(self.mapped("name:atlas", date(2017, 6, 30)))

    def test_each_filer_is_asked_apart(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        self.says("nvidia_2016", "2016-02-01", "Atlas", "shipped by Atlas", filer="nvidia")
        self.assertEqual([m.filer for m in match_judge.matches(self.store, self.found())], ["Diodes", "Nvidia"])

    def test_a_match_without_a_usable_answer_stands_and_is_counted(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        result = self.asked(Client(call=False))
        self.assertEqual(match_judge.summary(result), "0 question(s) answered, 1 asked now, 1 without a usable answer")
        self.assertEqual(match_judge.check(self.store, self.found()).awaiting, 1)
        self.assertEqual(self.mapped("name:atlas", date(2015, 6, 30)), f"cik:{ATLAS}")

    def test_an_unclear_match_stands_and_the_report_lists_it_apart(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        self.says("nvidia_2015", "2015-03-01", "Dell Inc.", "sold to Dell", "name:dell", "nvidia")
        self.asked(Client(CHIPS))
        self.says("nvidia_2014", "2014-03-01", "Dell Inc.", "bought by Dell", "name:dell", "nvidia")
        self.asked(Client({"Dell": "not known"}, verdict="unclear", confirms="unclear"))
        self.assertEqual(self.mapped("name:dell", date(2015, 6, 30)), f"cik:{DELL}")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            match_judge.report(match_judge.check(self.store, self.found()))
        self.assertEqual(out.getvalue().splitlines(), [
            "1 match(es) refused, 1 kept as unclear, 0 awaiting an answer.", "Refused:",
            f"- Atlas in Diodes's filings, matched to ATLAS CORP (CIK {ATLAS}): a chip partner", "Kept, but unclear:",
            f"- Dell Inc. in Nvidia's filings, matched to DELL INC (CIK {DELL}): a chip partner"])

    def test_a_refusal_the_comparison_does_not_bear_out_leaves_the_match(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        self.asked(Client(CHIPS, confirms="same"))
        self.assertEqual(self.mapped("name:atlas", date(2015, 6, 30)), f"cik:{ATLAS}")
        self.assertEqual(self.errors.getvalue(), "")

    def test_a_same_verdict_that_names_another_company_is_compared_and_can_be_refused(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "relationships with Atlas")
        self.asked(Client({"Transportation": "Advanced Technology Labs"}, verdict="same"))
        self.assertIsNone(self.mapped("name:atlas", date(2015, 6, 30)))

    def test_a_refused_past_mention_is_not_passed_over(self):
        self.says("diodes_2015", "2015-02-01", "Atlas", "acquired Atlas", status="past")
        self.says("diodes_2016", "2016-02-01", "Atlas Research Group", "bought Atlas Research Group", status="past")
        self.asked(Client({"Research Group": "Atlas Research Group"}))
        self.assertEqual(self.mapped("name:atlas", date(2015, 6, 30)), f"cik:{ATLAS}")
        self.assertIsNone(self.mapped("name:atlas", date(2016, 6, 30)))


if __name__ == "__main__":
    unittest.main()
