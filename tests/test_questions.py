"""The evidence half of the question layer, on a fictional company's 10-K. Nothing is fetched: every SEC response comes from the
pages below."""

import unittest
from unittest import mock

from linkgraph import filing, questions
from linkgraph import loading as loader
from linkgraph.core.errors import LinkgraphError
from linkgraph.parsing.passages import RULESET
from linkgraph.parsing.tree import build_tree, text_stream
from linkgraph.questions import quotes
from linkgraph.sources.sec import transport
from linkgraph.sources.sec.delivery import without_delivery_script

from .hand_hints import in_place_of_edgartools

CIK, ACCESSION = "0000000002", "0000000002-26-000001"
BASE = "https://www.sec.gov/Archives/edgar/data/2/000000000226000001"
PRIMARY_NAME = "quill-20251231.htm"
FILING = {"cik": CIK, "accession": ACCESSION, "form": "10-K", "primary_document": PRIMARY_NAME,
          "filing_date": "2026-02-20", "report_date": "2025-12-31"}
ENTITY = {"cik": CIK, "ticker": "QUIL", "company_name": "Quillfeather Instruments Inc. (fictional)"}

INDEX = f"""<html><body><table class="tableFile" summary="Document Format Files">
<tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
<tr><td>1</td><td>10-K</td><td>{PRIMARY_NAME}</td><td>10-K</td><td>1 MB</td></tr></table></body></html>""".encode()

GROSS_MARGIN_SENTENCE = ("Gross margin increased to 41.5% in 2025 from 38.2% in 2024, primarily due to lower lens glass costs and a "
                         "higher mix of observatory telescopes.")
PRIMARY = f"""<html><body><p>QUILLFEATHER INSTRUMENTS INC. ANNUAL REPORT ON FORM 10-K</p>
<p><b>Item 1. Business</b></p>
<p>Quillfeather Instruments makes brass telescopes and sells them to observatories &amp; schools.</p>
<p><b>Item 1A. Risk Factors</b></p>
<p>The Company depends on a single supplier of lens glass. A disruption at that supplier could delay shipments.</p>
<p><b>Item 7. Management's Discussion and Analysis</b></p>
<p><b>Gross Margin</b></p>
<p>Net sales rose during the year. {GROSS_MARGIN_SENTENCE} Operating expenses were flat.</p>
<p>(In thousands)</p>
<table><tr><td></td><td>2025</td><td>2024</td></tr><tr><td>Net sales</td><td>$ 12,400</td><td>$ 11,100</td></tr>
<tr><td>Cost of sales</td><td>7,254</td><td>6,862</td></tr><tr><td>Gross margin</td><td>5,146</td><td>4,238</td></tr></table>
</body></html>""".encode()

PAGES = {f"{BASE}/{PRIMARY_NAME}": PRIMARY, f"{BASE}/{ACCESSION}-index.htm": INDEX}


class FakeSec:
    """Serves PAGES and records each URL asked for; anything else fails as SEC's 404 would."""

    def __init__(self):
        self.asked: list[str] = []

    def __call__(self, url, **_):
        self.asked.append(url)
        if url not in PAGES:
            raise LinkgraphError(f"HTTP 404 for {url}")
        return PAGES[url]


def ask(question, **options):
    return questions.evidence(accession=ACCESSION, ticker="QUIL", question=question, **options)


class Case(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec()
        hints = in_place_of_edgartools()
        hints.start()
        self.addCleanup(hints.stop)
        for target, value in (("linkgraph.sources.sec.transport.http_get", self.sec),
                              ("linkgraph.filing.resolve_entity", mock.Mock(return_value=dict(ENTITY))),
                              ("linkgraph.filing._filing", mock.Mock(return_value=dict(FILING)))):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)


class EvidenceTest(Case):
    QUESTIONS = ("Why did gross margin change?", "What was gross margin in 2025?", "Who supplies lens glass?",
                 "What does the company sell to observatories and schools?")

    def test_every_returned_quote_verifies(self):
        for question in self.QUESTIONS:
            with self.subTest(question=question):
                out = ask(question)
                self.assertTrue(out["evidence"])
                self.assertEqual(out["dropped"], 0)
                self.assertTrue(all(r["verification"]["verified"] for r in out["evidence"]))
                public = filing.verify_citations(accession=ACCESSION, ticker="QUIL", citations=[
                    {"narrative_id": r["passage_id"], "quote": r["quote"]} for r in out["evidence"]])
                self.assertTrue(public["all_verified"])

    def test_the_sentence_carrying_the_terms_is_quoted(self):
        out = ask("Why did gross margin change?")
        self.assertEqual(out["route"], questions.NARRATIVE)
        prose = next(r for r in out["evidence"] if r["kind"] == "paragraph")
        self.assertEqual(prose["quote"], GROSS_MARGIN_SENTENCE)
        self.assertEqual(prose["matched_terms"], ["gross", "margin"])  # in so small a filing "gross" is common, so no phrase
        self.assertEqual(prose["section"], "item_7")

    def test_the_place_of_a_prose_passage_in_the_text_stream_holds_the_quoted_words(self):
        content, _ = without_delivery_script(transport.http_get(f"{BASE}/{PRIMARY_NAME}"))
        stream = text_stream(build_tree(content))
        for question in self.QUESTIONS:
            for record in ask(question)["evidence"]:
                if record["kind"] == "table":
                    continue
                with self.subTest(question=question, passage=record["passage_id"]):
                    self.assertEqual(record["document"], PRIMARY_NAME)
                    shown = " ".join(stream[record["start"]:record["end"]].split())
                    self.assertIn(" ".join(record["quote"].split()), shown)

    def test_a_table_hit_quotes_a_displayed_row(self):
        out = ask("What was gross margin in 2025?")
        table = next(r for r in out["evidence"] if r["kind"] == "table")
        self.assertEqual((table["quote"], table["quote_source"]), ("Gross margin 5,146 4,238", "table_row"))
        self.assertTrue(table["verification"]["table"])
        shown = filing.read_table(accession=ACCESSION, ticker="QUIL", narrative_id=table["passage_id"])
        self.assertIn(table["quote"], [" ".join(cell for cell in row if cell) for row in shown["rows"]])
        self.assertEqual((table["start"], table["end"], table["section"]), (shown["start"], shown["end"], shown["section"]))
        self.assertEqual((shown["header_lines"], shown["headers_from"]), (["2025 2024"], "edgartools"))
        self.assertFalse({"scales", "currency", "label_blocks", "warnings"} & set(shown))

    def test_passage_ids_are_the_loaders_own(self):
        by_id = loader.load(FILING).by_id
        for question in self.QUESTIONS:
            for record in ask(question)["evidence"]:
                with self.subTest(question=question, passage=record["passage_id"]):
                    passage = by_id[record["passage_id"]]
                    self.assertEqual(record["passage_id"], passage.narrative_id)
                    self.assertRegex(record["passage_id"], r"\A[0-9a-f]{16}\Z")
                    self.assertEqual(record["ruleset"], RULESET)
                    self.assertEqual((record["document"], record["start"], record["end"], record["section"],
                                      record["heading_path"], record["kind"]),
                                     (passage.document, passage.start, passage.end, passage.section_key, list(passage.heading_path),
                                      passage.kind))

    def test_ranks_and_scores_come_from_the_search(self):
        records = ask("Why did gross margin change?", limit=3)["evidence"]
        self.assertEqual([r["rank"] for r in records], [1, 2, 3][:len(records)])
        self.assertEqual([r["score"] for r in records], sorted((r["score"] for r in records), reverse=True))

    def test_header_and_notices(self):
        out = ask("Who supplies lens glass?")
        _, _, loaded = filing.load(ACCESSION, "QUIL", None)
        self.assertEqual((out["entity"], out["filing"]["accession"], out["ruleset"], out["digest"]),
                         (ENTITY, ACCESSION, RULESET, loaded.result.digest))
        self.assertEqual([s["name"] for s in out["sources"]], [PRIMARY_NAME])
        self.assertEqual(out["content_notice"], filing.CONTENT_NOTICE)
        self.assertIn("not that it is true", out["evidence_notice"])
        self.assertEqual((out["search"]["method"], out["search"]["terms"]), ("bm25_v2", ["Who", "supplies", "lens", "glass?"]))
        self.assertEqual(out["evidence"][0]["section"], "item_1a")

    def test_nothing_is_fetched_beyond_the_filing_load(self):
        ask("Why did gross margin change?")
        self.assertEqual(set(self.sec.asked), set(PAGES))

    def test_no_matching_words_returns_no_evidence(self):
        out = ask("zeppelin quorum?")
        self.assertEqual((out["evidence"], out["dropped"], out["search"]["total_matches"]), ([], 0, 0))
        self.assertIn("no passage or table of this filing contains any of the question's words", out["notes"][-1])

    def test_a_question_without_words_raises(self):
        for question in ("?!", "   ", ""):
            with self.subTest(question=question), self.assertRaises(LinkgraphError):
                ask(question)
        with self.assertRaises(LinkgraphError):
            ask(None)

    def test_bad_limits_raise(self):
        for limit in (0, -1, 1.5, True, questions.MAX_LIMIT + 1):
            with self.subTest(limit=limit), self.assertRaises(LinkgraphError):
                ask("gross margin", limit=limit)

    def test_a_quote_that_does_not_verify_is_dropped_and_counted(self):
        broken = quotes.Quote("Gross margin increased to 41.5% in 2026", ("gross", "margin"))
        with mock.patch.object(quotes, "from_text", return_value=broken):
            out = ask("Why did gross margin change?")
        self.assertTrue(out["evidence"])
        self.assertEqual({r["kind"] for r in out["evidence"]}, {"table"})
        self.assertEqual(out["dropped"], len([n for n in out["notes"] if "did not verify" in n]))
        self.assertGreater(out["dropped"], 0)
        self.assertEqual(out["notes"][-1], f"{out['dropped']} of {out['dropped'] + len(out['evidence'])} search hits left out of the "
                                           "evidence, each named above")
        self.assertNotIn(broken.text, [r["quote"] for r in out["evidence"]])


class StructuredRouteTest(Case):
    def test_structured_question_returns_evidence_and_no_calculation(self):
        with mock.patch("linkgraph.filing._evidence.load") as facts:
            out = ask("What was gross margin in 2025?")
        facts.assert_not_called()
        self.assertEqual(out["route"], questions.STRUCTURED)
        self.assertEqual(out["route_basis"], {"line_items": ["gross margin"], "measure_cues": ["what was"], "narrative_cues": []})
        self.assertIsNone(out["calculation"])
        self.assertIn("condition 4", out["calculation_note"])
        self.assertIn("table", {r["kind"] for r in out["evidence"]})
        self.assertGreater(len(out["evidence"]), 1)
        self.assertTrue(all(r["verification"]["verified"] for r in out["evidence"]))

    def test_narrative_question_has_no_calculation_either(self):
        out = ask("Why did gross margin change?")
        self.assertIsNone(out["calculation"])
        self.assertIn("no figure is worked out", out["calculation_note"])


class RoutingTest(unittest.TestCase):
    def test_rule(self):
        for question, route in (("Why did gross margin change?", "narrative"), ("What were total net sales in 2026?", "structured"),
                                ("How much did research and development expense increase?", "structured"),
                                ("What was the effective tax rate?", "structured"), ("What caused the decline in net income?", "narrative"),
                                ("What risks does the company face from suppliers?", "narrative"),
                                ("Who are the company's main competitors?", "narrative"),
                                ("Net income as a % of net sales?", "structured"), ("What drove the increase in revenue?", "narrative")):
            with self.subTest(question=question):
                self.assertEqual(questions.classify(question)[0], route)


class QuoteTest(unittest.TestCase):
    def spans(self, text, terms):
        return quotes.term_spans([text], terms)[0]

    def test_stemmed_terms_are_found_where_the_search_finds_them(self):
        spans = self.spans("Margins changed as the margin rose.", ["margin", "change?"])
        self.assertEqual(spans, {"margin": [(0, 7), (23, 29)], "change?": [(8, 15)]})

    def test_a_number_ending_a_sentence_is_never_split(self):
        text = "Revenue was $136.9 billion in 2025. It rose 4.2 percent. Costs were flat."
        quote = quotes.from_text(text, self.spans(text, ["revenue", "billion"]))
        self.assertEqual(quote.text, "Revenue was $136.9 billion in 2025.")

    def test_two_adjoining_sentences_when_together_they_carry_more_terms(self):
        text = "Gross margin rose. Lens costs fell. The cause was cheaper glass."
        quote = quotes.from_text(text, self.spans(text, ["margin", "lens"]))
        self.assertEqual((quote.text, quote.matched_terms), ("Gross margin rose. Lens costs fell.", ("margin", "lens")))
        # Sentences that do not adjoin are never joined, since the joined text is not in the passage.
        quote = quotes.from_text(text, self.spans(text, ["margin", "glass"]))
        self.assertEqual((quote.text, quote.matched_terms), ("Gross margin rose.", ("margin",)))

    def test_a_long_sentence_is_trimmed_at_white_space(self):
        text = " ".join(["filler"] * 100) + " gross margin rose by 12,345.6 units " + " ".join(["filler"] * 100) + "."
        quote = quotes.from_text(text, self.spans(text, ["margin", "12,345.6"]))
        self.assertLessEqual(len(quote.text), quotes.MAX_QUOTE_CHARACTERS)
        self.assertTrue(quote.text.startswith("margin rose by 12,345.6 units filler"))
        self.assertIn(" " + quote.text + " ", " " + text + " ")

    def test_text_matching_only_on_headings_quotes_its_first_sentence(self):
        quote = quotes.from_text("First one. Second one.", {})
        self.assertEqual((quote.text, quote.matched_terms), ("First one.", ()))

    def test_rare_words_choose_quotes_over_common_ones(self):
        text = "Why did the board meet? It met twice. Gross margin fell."
        spans = self.spans(text, ["Why", "did", "the", "margin"])
        self.assertEqual(quotes.from_text(text, spans).text, "Why did the board meet?")
        weights = {"Why": 0.1, "did": 0.1, "the": 0.05, "margin": 2.0}
        self.assertEqual(quotes.from_text(text, spans, weights).text, "Gross margin fell.")

    def test_a_table_line_with_a_figure_beats_a_label(self):
        lines = ["Gross margin percentage:", "", "Gross margin $ 5,146 $ 4,238"]
        quote = quotes.from_lines(lines, quotes.term_spans(lines, ["gross", "margin"]))
        self.assertEqual(quote.text, "Gross margin $ 5,146 $ 4,238")
        self.assertIsNone(quotes.from_lines(["", " | "], [{}, {}]))


if __name__ == "__main__":
    unittest.main()


SECOND_TABLE = (b"<p>(In millions)</p><table><tr><td></td><td>2025</td><td>2024</td></tr>"
                b"<tr><td>Lens revenue</td><td>700</td><td>650</td></tr><tr><td>Mount revenue</td><td>500</td><td>450</td></tr></table>")


class SingleReadTest(Case):
    """Tables are shown from the reading held with the filing, so no document is fetched again for them."""

    def setUp(self):
        super().setUp()
        self.assertIn(b"</body>", PRIMARY)
        pages = mock.patch.dict(PAGES, {f"{BASE}/{PRIMARY_NAME}": PRIMARY.replace(b"</body>", SECOND_TABLE + b"</body>")})
        pages.start()
        self.addCleanup(pages.stop)

    def test_no_document_is_fetched_again_for_its_tables(self):
        _, _, loaded = filing.load(ACCESSION, "QUIL", None)
        self.assertGreaterEqual(len([p for p in loaded.result.blocks if p.kind == "table" and not p.text]), 2)
        self.sec.asked.clear()
        out = questions.evidence(accession=ACCESSION, question="How much was revenue?", ticker="QUIL")
        self.assertEqual(self.sec.asked, [])
        self.assertIn("table", {r["kind"] for r in out["evidence"]})
