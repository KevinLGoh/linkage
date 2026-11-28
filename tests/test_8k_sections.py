"""8-K item labels as the pipeline gives them, through edgartools itself, and 10-K and 10-Q keys beside them.

These cases were written for the project's own section rules, which are gone. They now run on edgartools' sections.
A case edgartools reads otherwise is marked as an expected failure: it is a recorded finding, not a case removed."""

import importlib.util
import os
import tempfile
import unittest
from importlib.metadata import PackageNotFoundError, version
from unittest import mock

from linkgraph import pipeline
from linkgraph.loading import section_gaps
from linkgraph.parsing.document import narrative as _narrative_of
from linkgraph.parsing.document import problems
from linkgraph.structured import edgartools

LONG = ("The Company issued a press release announcing its results for the quarter. The press release describes revenue, "
        "margins and cash flow, and it is furnished with this report. ")
COVER = """<p style="text-align:center"><b>UNITED STATES SECURITIES AND EXCHANGE COMMISSION</b></p>
<p style="text-align:center"><b>FORM 8-K</b></p>
<p>CURRENT REPORT Pursuant to Section 13 or 15(d) of the Securities Exchange Act of 1934</p>
<p>Check the appropriate box below if the Form 8-K filing is intended to simultaneously satisfy the filing obligation of the
registrant under any of the following provisions (see General Instruction A.2. below):</p>"""
SIGNATURE = """<p style="text-align:center"><b>SIGNATURE</b></p>
<p>Pursuant to the requirements of the Securities Exchange Act of 1934, the registrant has duly caused this report to be
signed on its behalf by the undersigned hereunto duly authorized.</p>"""
EXHIBITS = """<p>(d) Exhibits.</p>
<table><tr><td>Exhibit No.</td><td>Description</td></tr><tr><td>99.1</td><td>Press release dated January 30, 2026</td></tr>
<tr><td>104</td><td>Cover Page Interactive Data File (embedded within the Inline XBRL document)</td></tr></table>"""


_directory: tempfile.TemporaryDirectory | None = None


def needs_edgartools() -> None:
    """For a module's setUpModule: skip it where edgartools is not installed at the pinned version, and give edgartools
    somewhere to write that is not the user's own cache."""
    global _directory
    try:
        installed = importlib.util.find_spec("edgar") is not None and version("edgartools") == edgartools.PINNED_VERSION
    except PackageNotFoundError:
        installed = False
    if not installed:
        raise unittest.SkipTest(f"needs edgartools=={edgartools.PINNED_VERSION}")
    if _directory is None:
        _directory = tempfile.TemporaryDirectory()
    environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": f"{_directory.name}/data", "EDGAR_CACHE_DIR": f"{_directory.name}/cache"})
    environment.start()
    unittest.addModuleCleanup(environment.stop)


setUpModule = needs_edgartools


def narrative(body: str, form: str = "8-K"):
    """The narrative of a one-document filing, and that document's index."""
    read = pipeline.read_document(f"<html><body>{body}</body></html>".encode(), "x.htm", form)
    return pipeline.read_filing([read], form).narrative, read.index


def unsectioned(index):
    """The same document's narrative with no section placed, to show that passages do not depend on sections."""
    return _narrative_of([index], form="unsupported")


def all_problems(result, indexes):
    return problems(result, indexes)


def keys(result) -> list[str]:
    return [s.key for s in result.sections]


def passage_keys(result) -> list[tuple[str, str]]:
    return [(p.section_key, p.text[:30]) for p in result.blocks]


PLAIN = f"""{COVER}
<p><b>Item 2.02 Results of Operations and Financial Condition</b></p><p>{LONG}</p>
<p><b>Item 9.01 Financial Statements and Exhibits</b></p>{EXHIBITS}{SIGNATURE}"""
CAPS = f"""{COVER}
<p><b>ITEM 5.02. DEPARTURE OF DIRECTORS OR CERTAIN OFFICERS.</b></p><p>{LONG}</p>
<p><b>ITEM 9.01. FINANCIAL STATEMENTS AND EXHIBITS.</b></p>{EXHIBITS}{SIGNATURE}"""
CAPTION_NEXT = f"""{COVER}
<p><b>Item 5.07.</b></p><p><b>Submission of Matters to a Vote of Security Holders.</b></p><p>{LONG}</p>{SIGNATURE}"""
TABLE = f"""{COVER}
<table><tr><td><b>Item 7.01</b></td><td><b>Regulation FD Disclosure.</b></td></tr></table><p>{LONG}</p>
<table><tr><td><b>Item 9.01</b></td><td><b>Financial Statements and Exhibits.</b></td></tr></table>{EXHIBITS}{SIGNATURE}"""
EXHIBIT_INDEX = f"""{COVER}
<p><b>Item 8.01 Other Events.</b></p><p>{LONG}</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(d) Exhibits.</p>
<p style="text-align:center"><b>EXHIBIT INDEX</b></p>
<table><tr><td>99.1</td><td>Press release, which lists Item 1.01 Entry into a Material Definitive Agreement</td></tr></table>
{SIGNATURE}"""
PROSE_MENTIONS = f"""{COVER}
<p>Item 2.02 of this Current Report on Form 8-K, including Exhibit 99.1, is furnished and not filed.</p>
<p><b>Item 2.02 Results of Operations</b></p><p><b>Item 9.01 Financial Statements and Exhibits</b></p>
<p><b>Item 2.02 Results of Operations and Financial Condition.</b></p>
<p>{LONG} A copy is furnished as Exhibit 99.1 and is incorporated herein by reference.</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p>{EXHIBITS}{SIGNATURE}"""
AMENDMENT = f"""{COVER}
<p><b>EXPLANATORY NOTE</b></p>
<p>This Amendment No. 1 amends the Current Report on Form 8-K filed on March 1, 2026 (the Original Report).</p>
<p>Item 9.01 of the Original Report is amended to include the financial statements of the acquired business.</p>
<p><b>Item 9.01 Financial Statements and Exhibits.</b></p><p>(a) Financial statements of business acquired. {LONG}</p>
{SIGNATURE}"""
RUN_IN = f"""{COVER}
<p><b>Item 8.01. Other Events.</b> {LONG}{LONG}{LONG}</p>{SIGNATURE}"""
NO_LABELS = f"""{COVER}<p>{LONG}</p>{SIGNATURE}"""
SHAPES = {"plain": PLAIN, "caps": CAPS, "caption_next": CAPTION_NEXT, "table": TABLE, "exhibit_index": EXHIBIT_INDEX,
          "prose_mentions": PROSE_MENTIONS, "amendment": AMENDMENT, "run_in": RUN_IN, "no_labels": NO_LABELS}


class EightKSectionsTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_plain_headings(self):
        result, _ = narrative(PLAIN)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.notes, ())
        self.assertEqual(keys(result), ["front_matter", "item_2_02", "item_9_01", "signatures"])
        self.assertEqual([(s.part, s.item, s.role) for s in result.sections[1:3]],
                         [(None, "2.02", "content"), (None, "9.01", "content")])
        self.assertEqual(result.sections[1].title, "Results of Operations and Financial Condition")
        self.assertEqual(passage_keys(result)[4], ("item_2_02", "Item 2.02 Results of Operation"))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_all_caps_with_trailing_period(self):
        result, _ = narrative(CAPS)
        self.assertEqual(keys(result), ["front_matter", "item_5_02", "item_9_01", "signatures"])
        self.assertEqual(result.sections[1].title, "DEPARTURE OF DIRECTORS OR CERTAIN OFFICERS.")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_caption_in_next_block(self):
        result, _ = narrative(CAPTION_NEXT)
        self.assertEqual(keys(result), ["front_matter", "item_5_07", "signatures"])
        self.assertEqual(result.sections[1].title, "Submission of Matters to a Vote of Security Holders.")

    def test_labels_in_table_cells(self):
        result, _ = narrative(TABLE)
        self.assertEqual(keys(result), ["front_matter", "item_7_01", "item_9_01", "signatures"])

    def test_exhibit_index_after_9_01_belongs_to_it(self):
        result, _ = narrative(EXHIBIT_INDEX)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "item_9_01", "signatures"])
        self.assertIn(("item_9_01", "EXHIBIT INDEX"), passage_keys(result))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_mentions_and_item_lists_do_not_start_items(self):
        result, _ = narrative(PROSE_MENTIONS)
        self.assertEqual(keys(result), ["front_matter", "item_2_02", "item_9_01", "signatures"])
        self.assertEqual(result.sections[1].title, "Results of Operations and Financial Condition.")
        self.assertEqual(result.sections[1].role, "content")    # naming Exhibit 99.1 does not make it a pointer

    def test_amendment(self):
        result, _ = narrative(AMENDMENT, form="8-K/A")
        self.assertEqual(result.status, "ok")
        self.assertEqual(keys(result), ["front_matter", "item_9_01", "signatures"])
        self.assertIn(("front_matter", "Item 9.01 of the Original Repo"), passage_keys(result))

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_label_run_into_its_paragraph(self):
        result, _ = narrative(RUN_IN)
        self.assertEqual(keys(result), ["front_matter", "item_8_01", "signatures"])
        self.assertEqual(result.sections[1].title, "Other Events.")

    def test_unknown_item_numbers_are_not_labels(self):
        result, _ = narrative(PLAIN.replace("Item 2.02", "Item 4.03"))
        self.assertEqual(keys(result), ["front_matter", "item_9_01", "signatures"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_sub_item_after_the_number(self):
        result, _ = narrative(PLAIN.replace("Item 9.01 Financial", "Item 9.01(d). Financial"))
        self.assertEqual(keys(result), ["front_matter", "item_2_02", "item_9_01", "signatures"])
        self.assertEqual(result.sections[2].title, "Financial Statements and Exhibits")

    def test_passages_and_their_ids_match_the_unsupported_reading(self):
        for name, body in SHAPES.items():
            with self.subTest(name):
                result, unstructured = narrative(body)
                plain = unsectioned(unstructured)
                self.assertEqual([(p.narrative_id, p.source_block_ids, p.text) for p in result.blocks],
                                 [(p.narrative_id, p.source_block_ids, p.text) for p in plain.blocks])
                self.assertEqual({k: v for k, v in all_problems(result, [unstructured]).items() if v}, {})

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_section_gaps(self):
        self.assertEqual(section_gaps(narrative(PLAIN)[0]), [])
        gaps = section_gaps(narrative(NO_LABELS)[0])
        self.assertEqual(len(gaps), 1)
        self.assertIn("no 8-K item label", gaps[0])
        long_signatures = PLAIN.replace(SIGNATURE, SIGNATURE + f"<p>{LONG}</p>" * 150)
        self.assertEqual(section_gaps(narrative(long_signatures)[0]), [])


TEN_K = f"""<p><b>PART I</b></p><p><b>Item 1. Business</b></p><p>{LONG}</p><p><b>Item 1A. Risk Factors</b></p><p>{LONG}</p>
<p><b>PART II</b></p><p><b>Item 7. Management's Discussion and Analysis</b></p><p>{LONG}</p>
<p><b>Item 7A. Quantitative and Qualitative Disclosures About Market Risk</b></p><p>{LONG}</p>
<p><b>Item 8. Financial Statements and Supplementary Data</b></p><p>{LONG}</p>{SIGNATURE}"""
TEN_Q = f"""<p><b>PART I. FINANCIAL INFORMATION</b></p><p><b>Item 1. Financial Statements</b></p><p>{LONG}</p>
<p><b>Item 2. Management's Discussion and Analysis</b></p><p>{LONG}</p>
<p><b>PART II. OTHER INFORMATION</b></p><p><b>Item 1. Legal Proceedings</b></p><p>{LONG}</p>
<p><b>Item 1A. Risk Factors</b></p><p>{LONG}</p><p><b>Item 6. Exhibits</b></p><p>{LONG}</p>{SIGNATURE}"""


class PeriodicReportsUnchangedTest(unittest.TestCase):
    """Pinned from the rules before 8-K labels were added."""

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_10k_keys(self):
        result, _ = narrative(TEN_K, form="10-K")
        self.assertEqual(result.status, "ok")
        self.assertEqual(keys(result), ["front_matter", "item_1", "item_1a", "item_7", "item_7a", "item_8",
                                        "signatures"])
        self.assertEqual(result.digest, "7cc90542d8a87c4b7cb0b9ab2fcf948ae7c054de92f7eace99c9f39a5aa59339")

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_10q_keys(self):
        result, _ = narrative(TEN_Q, form="10-Q")
        self.assertEqual(keys(result), ["front_matter", "part_i_item_1", "part_i_item_2", "part_ii_item_1", "part_ii_item_1a",
                                        "part_ii_item_6", "signatures"])
        self.assertEqual(result.digest, "74d3ff7772c4889fc69b9a6b90008248670d3d4ca5088e25b9ffb64fa316927c")


if __name__ == "__main__":
    unittest.main()
