import unittest
from unittest import mock

from linkgraph.annotation import resolve_judge, resolve_semis
from linkgraph.llm.model import PROFILES, TOOL_CALLS, ModelTurn, Tokens, ToolCall
from tests import test_resolution_coverage as coverage


class Client:
    provider = "fake"

    def __init__(self, cik):
        self.cik, self.asked = cik, 0

    def turn(self, request, callbacks):
        self.asked += 1
        return ModelTurn("", [ToolCall("1", "choose_registrant", {"cik": self.cik, "reason": "named as its parent"})],
                         TOOL_CALLS, Tokens(input=400, output=20))


class AskTest(coverage.JudgementFixture):
    def test_the_command_asks_what_resolve_awaits_and_resolve_reads_the_answer(self):
        found = {("towerjazz",): self.entry}
        with mock.patch.object(resolve_semis, "filing_definitions", lambda: lambda slot: {}):
            inputs = resolve_judge.to_ask(found.items(), self.names)
        self.assertEqual(inputs, [self.question()])
        client = Client("0000928876")
        resolve_judge.ask(inputs, client, "m", PROFILES["claude-haiku-5-5"], 1.0)
        resolve_judge.ask(inputs, client, "m", PROFILES["claude-haiku-5-5"], 1.0)
        self.assertEqual(client.asked, 1)
        self.assertEqual(self.row(resolve_semis.judged_answers()), ("0000928876", "judgement"))

    def test_sheet_rows_sharing_a_key_are_each_asked_on_their_own_date(self):
        later = "TOWERJAZZ makes our wafers."
        entry = {**self.entry, "filings": {**self.entry["filings"], "m_2021": "2021-05-01"},
                 "quotes": {**self.entry["quotes"], "m_2021": {later}}}
        rows = [{"mention": mention, "mentions": "1", "roles": "supplier", "first_filing": on}
                for mention, on in (("TowerJazz", "2019-08-21"), ("TOWERJAZZ", "2021-05-01"))]
        with mock.patch.object(resolve_semis, "filing_definitions", lambda: lambda slot: {}):
            inputs = resolve_judge.to_ask([resolve_semis.sheet_entry(row, {("towerjazz",): entry}) for row in rows], self.names)
        self.assertEqual([i.splitlines()[:2] for i in inputs],
                         [["Name in the filing: TOWERJAZZ", "Filing date: 2021-05-01"],
                          ["Name in the filing: TowerJazz", "Filing date: 2019-08-21"]])
        self.assertIn(later, inputs[0])

    def test_only_the_named_models_answers_are_read(self):
        client = Client("0000928876")
        resolve_judge.ask([self.question()], client, "m", PROFILES["claude-haiku-5-5"], 1.0)
        (resolve_semis.judgement_folder() / resolve_semis.MODEL_FILE).write_text("other\n", encoding="utf-8")
        self.assertEqual(self.row(resolve_semis.judged_answers()), ("", "awaiting judgement"))


if __name__ == "__main__":
    unittest.main()
