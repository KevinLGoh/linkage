"""Model extraction in production: passages routed by section, tables read as rows, answers cached per passage by a paid
run, and the offline corpus pass reading only that cache."""

import io
import re
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from linkgraph.annotation import corpus_links, verify_corpus
from linkgraph.extract import model_arm
from linkgraph.llm.model import END, TOOL_CALLS, ModelError, ModelTurn, Tokens, ToolCall
from linkgraph.parsing.document import NarrativeBlock

ISSUER = "Example Corp"
APPLE = "Apple Inc. accounted for 25% of our net revenue in fiscal 2024."


def block(index, kind, text, section="item_1", start=0, end=0):
    return NarrativeBlock(f"n{index}", index, kind, text, section, "content", ("Business",), "main.htm", (f"b{index}",),
                          start, end)


TABLE = SimpleNamespace(header_lines=("Customers",), column_labels=("", "2024"), rows=(("Sony Group", "12%"), ("Dell", "11%")))


class Read:
    def view_at(self, start, end):
        return TABLE if start == 100 else None


def narrative(*blocks):
    return SimpleNamespace(blocks=blocks)


class FakeClient:
    """Records each passage's relationships from `answer(passage_text)`, numbered as the batch numbers them."""
    provider = "fake"

    def __init__(self, answer, stop=TOOL_CALLS, call=True):
        self.answer, self.stop, self.call, self.requests = answer, stop, call, []

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        self.requests.append(text)
        if not self.call:
            return ModelTurn("none", [], END, Tokens(input=500, output=20))
        found = []
        for number, passage in enumerate(re.split(r"(?m)^\[\d+\] ", text)[1:], 1):
            found += [{"passage": number, **r} for r in self.answer(passage)]
        return ModelTurn("", [ToolCall("1", "record_relationships", {"relationships": found})], self.stop,
                         Tokens(input=500, output=80))


def apple(passage):
    out = []
    if "Apple Inc." in passage:
        out.append({"counterparty": "Apple Inc.", "role": "customer", "status": "current", "exposure": "25% revenue",
                    "quote": "Apple Inc. accounted for 25% of our net revenue"})
    if "Sony Group" in passage:
        out.append({"counterparty": "Sony Group", "role": "customer", "status": "current", "exposure": "12% revenue",
                    "quote": "Sony Group 12%"})
        out.append({"counterparty": "Nintendo", "role": "customer", "status": "current", "exposure": "", "quote": "Nintendo 9%"})
    return out


class RoutingTest(unittest.TestCase):
    def test_headings_are_read_and_tables_as_their_rows(self):
        found = model_arm.passages(narrative(block(0, "heading", "Customers"), block(1, "paragraph", APPLE),
                                             block(2, "table", "", start=100, end=200), block(3, "table", "", start=300, end=400),
                                             block(4, "paragraph", "  ")), Read())
        self.assertEqual([(p.narrative_id, p.read_as) for p in found], [("n0", "text"), ("n1", "text"), ("n2", "table")])
        self.assertEqual(found[2].text, "Customers || 2024 || Sony Group 12% || Dell 11%")

    def test_only_the_routed_items_are_read(self):
        found = model_arm.passages(narrative(block(0, "paragraph", "Front", "front_matter"), block(1, "paragraph", APPLE, "item_7"),
                                             block(2, "paragraph", "Legal", "item_3"), block(3, "paragraph", "Risk", "item_1a")), Read())
        chosen, routing = model_arm.routed(found)
        self.assertEqual(([p.narrative_id for p in chosen], routing), (["n1", "n3"], model_arm.SECTIONS))

    def test_a_filing_with_no_routed_item_is_read_whole(self):
        found = model_arm.passages(narrative(block(0, "paragraph", "Front", "front_matter"), block(1, "paragraph", APPLE, "")), Read())
        chosen, routing = model_arm.routed(found)
        self.assertEqual((len(chosen), routing), (2, model_arm.WHOLE_FILING))

    def test_batches_fill_up_to_the_token_limit_and_a_long_passage_goes_alone(self):
        rows = [{"issuer": ISSUER, "section": "item_1", "heading": "", "text": "x" * 400} for _ in range(5)]
        rows.insert(2, {"issuer": ISSUER, "section": "item_1", "heading": "", "text": "y" * 4000})
        self.assertEqual([len(b) for b in model_arm.batches(rows, limit=300)], [2, 1, 2, 1])


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.cache = model_arm.cache_folder(self.root)
        found = model_arm.passages(narrative(block(0, "heading", "Customers"), block(1, "paragraph", APPLE),
                                             block(2, "table", "", start=100, end=200)), Read())
        self.passages = found
        self.rows = [p.row(ISSUER) for p in found]

    def test_answers_are_cached_per_passage_and_quotes_not_in_the_passage_are_dropped(self):
        client = FakeClient(apple)
        result = model_arm.extract(self.rows, client, "fake-model", self.cache)
        self.assertEqual((result["requests"], result["failed"]), (1, 0))
        self.assertEqual(model_arm.extracting_model(self.root), "fake-model")
        heading, text, table = (model_arm.answer(self.cache, "fake-model", r) for r in self.rows)
        self.assertEqual(heading, ([], 0))
        self.assertEqual([c.counterparty for c in text[0]], ["Apple Inc."])
        self.assertEqual(([c.counterparty for c in table[0]], table[1]), (["Sony Group"], 1))
        again = FakeClient(apple)
        model_arm.extract(self.rows, again, "fake-model", self.cache)
        self.assertEqual(again.requests, [])

    def test_a_reply_without_the_call_or_cut_off_caches_nothing(self):
        for client in (FakeClient(apple, call=False), FakeClient(apple, stop="length")):
            result = model_arm.extract(self.rows, client, "fake-model", self.cache)
            self.assertEqual(result["failed"], 3)
            self.assertIsNone(model_arm.answer(self.cache, "fake-model", self.rows[1]))

    def test_a_refused_batch_is_reported_and_only_unanswered_passages_are_asked_on_resume(self):
        class Filtered(FakeClient):
            def turn(self, request, callbacks):
                if APPLE in request.history[0]["text"]:
                    raise ModelError("blocked", "flagged")
                return super().turn(request, callbacks)

        self.rows[1]["slot"] = "example_8k"
        output = io.StringIO()
        with redirect_stderr(output):
            result = model_arm.extract(self.rows, Filtered(apple), "fake-model", self.cache, limit=1, jobs=3)
        self.assertEqual((result["requests"], result["failed"]), (3, 1))
        self.assertIn("1 unanswered passage(s) (model refused the request): example_8k/n1", output.getvalue())
        self.assertNotIn(APPLE, output.getvalue())
        self.assertEqual(model_arm.unanswered(self.rows, self.cache, "fake-model"), [self.rows[1]])

        again = FakeClient(apple)
        result = model_arm.extract(self.rows, again, "fake-model", self.cache)
        self.assertEqual((result["requests"], result["failed"]), (1, 0))
        self.assertIn(APPLE, again.requests[0])

    def test_a_passage_number_written_as_text_counts_and_one_outside_the_batch_caches_nothing(self):
        class Numbered(FakeClient):
            def __init__(self, shift):
                super().__init__(apple)
                self.shift = shift

            def turn(self, request, callbacks):
                turn = super().turn(request, callbacks)
                for r in turn.tool_calls[0].input["relationships"]:
                    r["passage"] = self.shift(r["passage"])
                return turn
        result = model_arm.extract(self.rows, Numbered(lambda n: n + 1), "fake-model", self.cache)
        self.assertEqual((result["failed"], model_arm.answer(self.cache, "fake-model", self.rows[1])), (3, None))
        model_arm.extract(self.rows, Numbered(str), "fake-model", self.cache)
        self.assertEqual([c.counterparty for c in model_arm.answer(self.cache, "fake-model", self.rows[1])[0]], ["Apple Inc."])

    def test_the_model_is_told_that_careers_and_histories_are_no_relationship(self):
        # Officers' biographies sit inside Item 1, so the model reads them and must not take a past employer for a link.
        sent = []

        class Recording(FakeClient):
            def turn(self, request, callbacks):
                sent.append(" ".join(request.system.split()))
                return super().turn(request, callbacks)
        model_arm.extract(self.rows, Recording(apple), "fake-model", self.cache)
        system = sent[0]
        self.assertIn("A relationship has two parties: the issuer itself and another company.", system)
        self.assertIn("a person's career, past jobs or board seats at another company state no relationship", system)
        self.assertIn("a company named only in the history of the issuer or of its people", system)
        self.assertIn("past (the issuer itself had it, but only in an earlier period)", system)
        self.assertIn("You read several numbered passages", system)
        self.assertIn("for all the passages together", system)

    def test_a_passage_repeated_in_another_filing_is_asked_once(self):
        client = FakeClient(apple)
        model_arm.extract(self.rows + self.rows, client, "fake-model", self.cache)
        self.assertEqual(len(re.findall(r"(?m)^\[\d+\] ", client.requests[0])), 3)

    def test_requests_sent_side_by_side_cache_what_one_at_a_time_does(self):
        one = model_arm.cache_folder(Path(tempfile.mkdtemp()))
        model_arm.extract(self.rows, FakeClient(apple), "fake-model", one, limit=1, jobs=1)
        client = FakeClient(apple)
        result = model_arm.extract(self.rows, client, "fake-model", self.cache, limit=1, jobs=3)
        self.assertEqual((result["requests"], result["failed"], len(client.requests)), (3, 0, 3))
        for row in self.rows:
            self.assertEqual(model_arm.answer(self.cache, "fake-model", row), model_arm.answer(one, "fake-model", row))

    def test_the_dry_run_counts_passages_and_requests(self):
        estimate = model_arm.dry_run(self.rows)
        self.assertEqual((estimate["passages"], estimate["requests"]), (3, 1))


class CorpusPassTest(unittest.TestCase):
    """corpus_links on one filing, with the parser, validator and structured readers stood in for."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "main.htm").write_bytes(b"<html></html>")
        self.entry = {"slot": "x_2024", "anchor": "nvidia", "company": ISSUER, "cik": "1", "filing_date": "2024-02-01",
                      "acceptance_datetime": "2024-02-01T21:00:00.000Z", "documents": [{"path": "main.htm", "name": "main.htm"}]}
        self.narrative = narrative(block(0, "heading", "Customers", "item_1"), block(1, "paragraph", APPLE, "item_1"),
                                   block(2, "table", "", "item_8", start=100, end=200), block(3, "paragraph", APPLE, "item_3"))

    def links(self):
        filing = SimpleNamespace(narrative=self.narrative)
        checked = SimpleNamespace(validator="v", status="ok", findings=[])
        with mock.patch.object(corpus_links.pipeline, "read_document", return_value=SimpleNamespace(notes=(), view_at=Read().view_at)), \
                mock.patch.object(corpus_links.pipeline, "read_filing", return_value=filing), \
                mock.patch.object(corpus_links.validate, "validate", return_value=checked), \
                mock.patch.object(corpus_links.facts, "customer_members", return_value=None):
            return corpus_links.filing_links(self.root, self.entry)

    def test_before_the_paid_run_every_routed_passage_awaits_and_gives_no_links(self):
        result = self.links()
        self.assertEqual(result["links"], [])
        self.assertEqual(result["model_extraction"][corpus_links.AWAITING], 3)
        self.assertEqual((result["economics"]["routed"]["passages"], result["economics"]["routed"]["routing"]), (3, "sections"))
        self.assertEqual(result["economics"]["whole_filing"]["passages"], 4)
        self.assertEqual(result["economics"]["routed"]["items_without_passages"], ["item_1a", "item_7"])

    def test_after_it_the_links_carry_the_model_and_the_passage_the_check_reads(self):
        rows = [p.row(ISSUER) for p in model_arm.routed(model_arm.passages(self.narrative, Read()))[0]]
        model_arm.extract(rows, FakeClient(apple), "fake-model", model_arm.cache_folder(self.root))
        result = self.links()
        self.assertEqual(result["model_extraction"][corpus_links.AWAITING], 0)
        self.assertEqual(result["model_extraction"]["dropped_quotes"], 1)
        self.assertEqual([(l["counterparty"], l["source"], l["read_as"], l["narrative_id"], l["source_check"], l["model"])
                          for l in result["links"]],
                         [("Apple Inc.", "llm", "text", "n1", True, "fake-model"), ("Sony Group", "llm", "table", "n2", True, "fake-model")])
        self.assertTrue(all(l["prompt_version"] == model_arm.PROMPT_VERSION for l in result["links"]))
        rows, claims, owners = verify_corpus.work({"x_2024": result})
        self.assertEqual([(r["row_id"], r["text"]) for r in rows],
                         [("x_2024|llm:n1", APPLE), ("x_2024|llm:n2", "Customers || 2024 || Sony Group 12% || Dell 11%")])
        self.assertEqual(owners["x_2024|llm:n2"], [("x_2024", 1)])


if __name__ == "__main__":
    unittest.main()
