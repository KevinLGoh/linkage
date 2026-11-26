"""Plain-text exhibits under ruleset plaintext_v5: the block rules, their invariants, and the opt-in exhibit path that reads them.
Nothing is fetched: every SEC response comes from the pages below."""

import unittest
from unittest import mock

from linkgraph import filing
from linkgraph.core.errors import LinkgraphError
from linkgraph.core.refs import Document, FilingId
from linkgraph.documents import loader
from linkgraph.documents.blocks import RULESET, extract
from linkgraph.documents.blocks.invariants import all_problems
from linkgraph.documents.blocks.models import block_id
from linkgraph.documents.blocks.rules import normalise
from linkgraph.documents.blocks.text import TEXT_RULESET, extract_text, source_lines, table_rows
from linkgraph.documents.passages.invariants import all_problems as passage_problems
from linkgraph.tables.text_reader import read_text_table

CIK, ACCESSION = "0000000001", "0000000001-00-000001"
BASE = "https://www.sec.gov/Archives/edgar/data/1/000000000100000001"
FILING = {"cik": CIK, "accession": ACCESSION, "form": "10-K", "primary_document": "acme-10k.htm",
          "filing_date": "2000-03-30", "report_date": "1999-12-31"}
ENTITY = {"cik": CIK, "ticker": "ACME", "company_name": "Acme Corp"}

EX21 = b"""<DOCUMENT>
<TYPE>EX-21
<SEQUENCE>5
<FILENAME>ex21.txt
<DESCRIPTION>SUBSIDIARIES OF THE REGISTRANT
<TEXT>
<PAGE>

                                                                      EXHIBIT 21

                           SUBSIDIARIES OF ACME CORP

<TABLE>
<CAPTION>
                                                    JURISDICTION OF
NAME                                                INCORPORATION         OWNED
----                                                ---------------       -----
<S>                                                 <C>                   <C>
Acme Holdings LLC.................................  Delaware               100%
Acme Europe B.V...................................  Netherlands            100%
Acme Japan K.K....................................  Japan                   60%
</TABLE>

*   Other subsidiaries are omitted because, considered in the aggregate, they
    would not constitute a significant subsidiary.
</TEXT>
</DOCUMENT>
"""

ALIGNED = b"""SUBSIDIARIES

Acme Anvils Ltd.            England          100%
Acme Canada Inc.            Ontario          100%
Acme Brasil Ltda.           Brazil            75%

The Company owns each subsidiary directly.  None of them is a bank.  Each of them
files its own accounts.  The Company guarantees none of their debts.  This note
is given for the year.  It is not a part of the consolidated statements at all.
"""

RULED = b"""Name                        Country          Owned
----                        -------          -----
Acme Anvils Ltd.            England          100%
Acme Canada Inc.            Canada           100%
Acme Brasil Ltda.           Brazil            75%
"""

EX10 = b"""<DOCUMENT>
<TYPE>EX-10.1
<SEQUENCE>2
<FILENAME>ex10-1.txt
<DESCRIPTION>EMPLOYMENT AGREEMENT
<TEXT>
<PAGE>
                              EMPLOYMENT AGREEMENT

    This Employment Agreement is made between Acme Corp and Jane Roe, effective
January 1, 2000, and sets out the terms on which the Executive serves Acme.

ARTICLE I

DUTIES
------

    1.1  Position.  The Executive shall serve as Chief Financial Officer of the
Company and shall report to the Chief Executive Officer of the Company, with such
duties as the Board may assign to the Executive from time to time, so long as

                                       1
<PAGE>
they are consistent with the position of a chief financial officer.

SECTION 2. COMPENSATION.

    The Company shall pay the Executive a base salary of $500,000 per year,
payable in equal installments, and shall review it each year.
\x0c
                                       2
</TEXT>
</DOCUMENT>
"""

LATIN1 = "EXHIBIT 21\n\nSociété Générale Acme S.A.\nAcme München GmbH\nAcme España S.L.\n".encode("latin-1")

INDEX = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
  <tr><th>Seq</th><th>Description</th><th>Document</th><th>Type</th><th>Size</th></tr>
  <tr><td>1</td><td>10-K</td><td>acme-10k.htm</td><td>10-K</td><td>1 MB</td></tr>
  <tr><td>2</td><td>EMPLOYMENT AGREEMENT</td><td>ex10-1.txt</td><td>EX-10.1</td><td>9 KB</td></tr>
  <tr><td>3</td><td>SCANNED CONTRACT</td><td>ex10-2.pdf</td><td>EX-10.2</td><td>9 KB</td></tr>
  <tr><td>4</td><td>ANNUAL REPORT</td><td>ex13.txt</td><td>EX-13</td><td>2 MB</td></tr>
  <tr><td>5</td><td>SUBSIDIARIES</td><td>ex21.txt</td><td>EX-21</td><td>9 KB</td></tr>
</table></body></html>"""

PRIMARY = b"""<html><body><p><b>Item 1. Business</b></p><p>Acme Corp makes anvils and sells them in North America and Europe.</p>
<p><b>Item 7. Management's Discussion and Analysis</b></p><p>Revenue grew because anvil prices rose during the year.</p></body></html>"""

PAGES = {f"{BASE}/{ACCESSION}-index.htm": INDEX, f"{BASE}/acme-10k.htm": PRIMARY, f"{BASE}/ex10-1.txt": EX10,
         f"{BASE}/ex13.txt": b"ANNUAL REPORT\n\nAcme had a good year.\n", f"{BASE}/ex21.txt": EX21}


def read(raw: bytes, name: str = "ex21.txt"):
    return extract_text(Document.of(f"{BASE}/{name}", name, raw, FilingId(CIK, ACCESSION)), role="exhibit")


def clean(document, raw):
    return {k: v for k, v in all_problems(document, raw).items() if v}


class BlockRulesTest(unittest.TestCase):
    def test_sgml_wrapper_is_excluded_and_the_edgar_table_is_one_block(self):
        document = read(EX21)
        self.assertEqual((document.ruleset, document.encoding), (TEXT_RULESET, "utf-8"))
        self.assertEqual([b.block_type for b in document.blocks], ["heading", "heading", "table", "footnote"])
        self.assertEqual(document.blocks[1].text, "SUBSIDIARIES OF ACME CORP")
        table = document.blocks[2]
        self.assertEqual((table.table.rows, table.table.columns, dict(table.signals)), (5, 3, {"edgar_table": True}))
        self.assertTrue(table.text.startswith("JURISDICTION OF NAME INCORPORATION OWNED Acme Holdings LLC..."))
        self.assertTrue(table.text.endswith("... Japan 60%"))
        excluded = [EX21[e.start:e.end].decode() for e in document.excluded]
        for marker in ("<DOCUMENT>", "<TYPE>EX-21", "<DESCRIPTION>SUBSIDIARIES OF THE REGISTRANT", "<TEXT>", "<PAGE>", "<TABLE>",
                       "<CAPTION>", "<S>", "<C>", "----", "</TABLE>", "</TEXT>", "</DOCUMENT>"):
            self.assertIn(marker, excluded)
        self.assertEqual({e.reason for e in document.excluded}, {"non_content"})
        self.assertEqual(clean(document, EX21), {})

    def test_spans_are_exact(self):
        for raw in (EX21, EX10, ALIGNED, LATIN1):
            document = read(raw)
            inside = [(e.start, e.end) for e in document.excluded]
            for block in document.blocks:
                with self.subTest(block=block.text[:30]):
                    if not any(block.span.start <= a and b <= block.span.end for a, b in inside):
                        self.assertEqual(normalise(raw[block.span.start:block.span.end].decode(document.encoding)), block.text)
                    self.assertFalse(raw[block.span.start:block.span.start + 1].isspace())
                    self.assertFalse(raw[block.span.end - 1:block.span.end].isspace())

    def test_table_rows_and_labels(self):
        document = read(EX21)
        table = document.blocks[2]
        lines = [line for line in source_lines(EX21, "utf-8")
                 if line.stripped and table.span.start <= line.byte(line.indent) and line.byte(line.end_column) <= table.span.end]
        read_back = table_rows(lines)
        self.assertEqual(read_back.column_labels, ("NAME", "JURISDICTION OF INCORPORATION", "OWNED"))
        self.assertEqual(read_back.rows, (("Acme Holdings LLC", "Delaware", "100%"), ("Acme Europe B.V.", "Netherlands", "100%"),
                                          ("Acme Japan K.K.", "Japan", "60%")))
        self.assertEqual(table_rows(lines, find_header=False).column_labels, ())

    def test_leaders_are_dropped_and_a_word_keeps_its_period(self):
        raw = (b"Acme Japan Inc..............  Japan\n"
               b"Acme Anvils Limited.........  England\n"
               b"Acme Rockets Inc. . . . . .   Nevada\n"
               b"Acme Canada Co. ............  Ontario\n")
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped]).rows
        self.assertEqual(rows, (("Acme Japan Inc.", "Japan"), ("Acme Anvils Limited", "England"), ("Acme Rockets Inc.", "Nevada"),
                                ("Acme Canada Co.", "Ontario")))

    def test_an_unlisted_abbreviation_keeps_its_period_and_an_ordinary_word_does_not(self):
        raw = (b"Acme India Pvt.............  India\n"
               b"Acme Hungary Kft...........  Hungary\n"
               b"Acme Holdings LLC..........  Delaware\n"
               b"Acme Deutschland GmbH......  Germany\n"
               b"Fees.......................  Ireland\n"
               b"Art........................  Italy\n")
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped]).rows
        self.assertEqual([row[0] for row in rows], ["Acme India Pvt.", "Acme Hungary Kft.", "Acme Holdings LLC", "Acme Deutschland GmbH",
                                                    "Fees", "Art"])

    def test_a_word_the_table_writes_with_a_period_keeps_it_before_a_leader(self):
        raw = (b"Acme Intl., Ltd.                Delaware\n"
               b"Acme Trading Intl.............  Delaware\n"
               b"Acme Ind. and Trading Co.       Ohio\n"
               b"Acme Ind......................  Ohio\n"
               b"Acme India PVT.                 India\n"
               b"Acme Exports PVT..............  India\n"
               b"Acme Holdings LLC.............  Delaware\n"
               b"Taxes and Fees.\n"
               b"Fees..........................  Ireland\n"
               b"Act...........................  Italy\n")
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped]).rows
        self.assertEqual([row[0] for row in rows], [
            "Acme Intl., Ltd.", "Acme Trading Intl.", "Acme Ind. and Trading Co.", "Acme Ind.", "Acme India PVT.",
            "Acme Exports PVT.", "Acme Holdings LLC", "Taxes and Fees.", "Fees", "Act"])
        contents = (b"2.1  Loans.  Notes....................  12\n"
                    b"2.2  Repayment of Loans...............  14\n"
                    b"2.3  Interest.........................  15\n")
        rows = table_rows([line for line in source_lines(contents, "utf-8") if line.stripped]).rows
        self.assertEqual([row[1] for row in rows], ["Loans. Notes", "Repayment of Loans", "Interest"])

    def test_a_word_the_document_writes_with_a_period_before_a_comma_keeps_it_before_a_leader(self):
        raw = (b"Acme Intl., the Owner, will notify the Agent.   The Agent shall appoint\n"
               b"Acme Ind. as its agent, and it shall act so.\n\n"
               b"Acme Trading Intl..............   Delaware\n"
               b"Acme Ind.......................   Ohio\n"
               b"Agent..........................   Ohio\n")
        document = read(raw)
        table = next(b for b in document.blocks if b.block_type == "table")
        view = read_text_table(raw, table.span.start, table.span.end, "utf-8")
        self.assertEqual([row[0] for row in view.rows], ["Acme Trading Intl.", "Acme Ind", "Agent"])
        lines = [line for line in source_lines(raw, "utf-8") if line.stripped][2:]
        self.assertEqual([row[0] for row in table_rows(lines).rows], ["Acme Trading Intl", "Acme Ind", "Agent"])

    def test_a_leader_running_into_a_page_number_is_a_gutter(self):
        raw = (b"<TABLE>\n"
               b"                                        Page\n"
               b"1. EMPLOYMENT..............................5\n"
               b"2. PERIOD OF EMPLOYMENT....................5\n"
               b"         2.1 RENEWAL......................12\n"
               b"</TABLE>\n")
        document = read(raw)
        self.assertEqual((document.blocks[0].block_type, document.blocks[0].table.columns), ("table", 2))
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped and not line.tags]).rows
        self.assertEqual(rows, (("", "Page"), ("1. EMPLOYMENT", "5"), ("2. PERIOD OF EMPLOYMENT", "5"), ("2.1 RENEWAL", "12")))
        self.assertEqual(clean(document, raw), {})

    def test_a_wrapped_name_is_one_row(self):
        raw = (b"Subsidiaries:\n"
               b"Acme Fermentation Products                Puerto Rico      100\n"
               b" de Puerto Rico, Inc.\n"
               b"Acme Home Services of                     New York         100\n"
               b"New York, Inc.\n"
               b"Acme Laboratories (Malaysia)\n"
               b"  Sdn. Bhd.                               Malaysia          60\n"
               b"Acme Holdings Corporation                 Delaware         100\n"
               b"  Acme Leasing Corporation                Delaware         100\n"
               b"Acme Trade Services, Ltd.\n"
               b"Acme Trust Company                        Nevada           100\n")
        lines = [line for line in source_lines(raw, "utf-8") if line.stripped]
        self.assertEqual(table_rows(lines).rows, (
            ("Subsidiaries:", "", ""), ("Acme Fermentation Products de Puerto Rico, Inc.", "Puerto Rico", "100"),
            ("Acme Home Services of New York, Inc.", "New York", "100"), ("Acme Laboratories (Malaysia) Sdn. Bhd.", "Malaysia", "60"),
            ("Acme Holdings Corporation", "Delaware", "100"), ("Acme Leasing Corporation", "Delaware", "100"),
            ("Acme Trade Services, Ltd.", "", ""), ("Acme Trust Company", "Nevada", "100")))
        wrapped = b"<TABLE>\n" + raw + b"</TABLE>\n"
        table = read(wrapped).blocks[0]
        self.assertEqual((table.block_type, table.table.rows, table.table.columns), ("table", 11, 3))
        view = read_text_table(wrapped, table.span.start, table.span.end, "utf-8")
        self.assertEqual(len(view.rows), 8)

    def test_a_line_set_solid_in_a_table_spaced_by_blank_lines_ends_its_row(self):
        raw = (b"Acme Laboratorios, Limitada                Portugal\n\n\n"
               b"Acmefarma - Promocao de Produtos           Portugal\n"
               b"Farmaceuticos, Limitada\n\n\n"
               b"Acme Trade Services, Ltd.\n\n\n"
               b"Acme Laboratories (Singapore)              Singapore\n")
        lines = [line for line in source_lines(raw, "utf-8") if line.stripped]
        self.assertEqual(table_rows(lines).rows, (
            ("Acme Laboratorios, Limitada", "Portugal"), ("Acmefarma - Promocao de Produtos Farmaceuticos, Limitada", "Portugal"),
            ("Acme Trade Services, Ltd.", ""), ("Acme Laboratories (Singapore)", "Singapore")))
        solid = raw.replace(b"\n\n\n", b"\n")
        self.assertEqual(len(table_rows([line for line in source_lines(solid, "utf-8") if line.stripped]).rows), 5)

    def test_a_name_left_in_a_bracket_or_taken_up_with_a_connector_is_one_row_in_a_solid_table(self):
        raw = (b"Acme Fermentation Products (Puerto        Puerto Rico\n"
               b"Rico), Inc.\n"
               b"Acme Smith, Jones                         Delaware\n"
               b"& Co. Limited\n"
               b"Acme Steel Works                          Ohio\n"
               b"And Foundry Company\n"
               b"Acme Specialized Services, Inc.           Utah\n"
               b"Acme Trade Services, Ltd.\n"
               b"Acme Laboratories                         Delaware\n"
               b"Purchasing Company LLC\n")
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped]).rows
        self.assertEqual(rows, (
            ("Acme Fermentation Products (Puerto Rico), Inc.", "Puerto Rico"), ("Acme Smith, Jones & Co. Limited", "Delaware"),
            ("Acme Steel Works And Foundry Company", "Ohio"), ("Acme Specialized Services, Inc.", "Utah"),
            ("Acme Trade Services, Ltd.", ""), ("Acme Laboratories", "Delaware"), ("Purchasing Company LLC", "")))

    def test_a_title_wrapped_before_its_page_number_is_one_row(self):
        raw = (b"                                                       PAGE\n"
               b"SECTION 4.  CONDITIONS PRECEDENT TO ADDITIONAL LOANS\n"
               b"            ON OR AFTER THE EFFECTIVE DATE..............19\n"
               b"    4.1     Conditions to the Initial Loans.............19\n"
               b"            (d) Alcatel Procurement Agreement...........20\n"
               b"            (e) Alcatel Credit Agreement; Other\n"
               b"                Alcatel Documents.......................20\n")
        rows = table_rows([line for line in source_lines(raw, "utf-8") if line.stripped]).rows
        self.assertEqual(rows, (
            ("", "", "PAGE"), ("SECTION 4.", "CONDITIONS PRECEDENT TO ADDITIONAL LOANS ON OR AFTER THE EFFECTIVE DATE", "19"),
            ("4.1", "Conditions to the Initial Loans", "19"), ("", "(d) Alcatel Procurement Agreement", "20"),
            ("", "(e) Alcatel Credit Agreement; Other Alcatel Documents", "20")))
        labels = (b"     NUMBER OF\n"
                  b"     DEFERRED                     DISTRIBUTION DATE\n"
                  b"     UNITS        VESTING DATE    IF NO DEFERRAL\n"
                  b"1.   150,000      June 4, 2000    January 1, 2003\n")
        rows = table_rows([line for line in source_lines(labels, "utf-8") if line.stripped]).rows
        self.assertEqual(rows[:2], (("", "NUMBER OF", "", ""), ("", "DEFERRED", "", "DISTRIBUTION DATE")))

    def test_a_notice_address_whose_line_covers_the_gutter_reads_no_rows(self):
        raw = (b"<TABLE>\n<S>                            <C>\n\n"
               b"                  IF TO THE EXECUTIVE:      The most recent address on\n"
               b"                                            file for the Executive at Acme\n\n"
               b"                  IF TO THE COMPANY:\n\n"
               b"                 Attention:  General Counsel\n\n</TABLE>\n")
        document = read(raw, "ex10-1.txt")
        table = document.blocks[0]
        self.assertEqual((table.block_type, table.table.columns), ("table", 1))
        self.assertIsNone(read_text_table(raw, table.span.start, table.span.end, "utf-8"))
        self.assertIn("IF TO THE COMPANY: Attention: General Counsel", table.text)

    def test_aligned_columns_are_a_table_and_sentence_spacing_is_not(self):
        document = read(ALIGNED)
        self.assertEqual([(b.block_type, dict(b.signals).get("aligned_columns")) for b in document.blocks],
                         [("heading", None), ("table", True), ("paragraph", None)])
        self.assertEqual((document.blocks[1].table.rows, document.blocks[1].table.columns), (3, 3))
        self.assertEqual(clean(document, ALIGNED), {})

    def test_ruled_column_labels_stay_with_their_table(self):
        document = read(RULED)
        self.assertEqual([b.block_type for b in document.blocks], ["table"])
        lines = [line for line in source_lines(RULED, "utf-8") if line.stripped]
        self.assertEqual(table_rows(lines).column_labels, ("Name", "Country", "Owned"))
        self.assertEqual(clean(document, RULED), {})

    def test_a_byte_order_mark_and_invisible_lines_make_no_block(self):
        raw = b"\xef\xbb\xbf" + EX21.replace(b"<TEXT>\n", b"<TEXT>\n\xc2\xad\n")
        document = read(raw)
        self.assertEqual([b.block_type for b in document.blocks], ["heading", "heading", "table", "footnote"])
        self.assertEqual(clean(document, raw), {})

    def test_a_sentence_wrapped_short_of_the_measure_runs_on(self):
        raw = (b"    The Company shall pay the Executive a base salary each year, as set by the Board,\n"
               b"payable monthly. It is reviewed in March of each year by the Compensation Committee\n\n"
               b"1. TERM. This Agreement relates to the period of employment\n"
               b"described in the letter, and ends when the Executive leaves the Company or retires.\n")
        self.assertEqual([b.block_type for b in read(raw).blocks], ["paragraph", "paragraph"])

    def test_a_sentence_broken_early_inside_a_paragraph_runs_on(self):
        raw = (b"     The Trust Fund shall be composed of the Acme Stock Fund, effective as of\n"
               b"     March 1, 2001, and such other Investment Funds as shall be designated by\n"
               b"     the Company.  Prior to March 1, 2001,\n"
               b"     the Trust Fund also included the Acme Bond Fund, and all references in\n"
               b"     the Plan to such Funds shall be construed in a manner consistent with it.\n\n"
               b"                               ACME BANK N.V.\n"
               b"                            as Syndication Agent\n")
        self.assertEqual([(b.block_type, b.text[:14]) for b in read(raw, "ex10-1.txt").blocks],
                         [("paragraph", "The Trust Fund"), ("heading", "ACME BANK N.V."), ("heading", "as Syndication")])

    def test_contract_headings_paragraphs_and_page_breaks(self):
        document = read(EX10, "ex10-1.txt")
        self.assertEqual([(b.block_type, b.text[:24]) for b in document.blocks], [
            ("heading", "EMPLOYMENT AGREEMENT"), ("paragraph", "This Employment Agreemen"), ("heading", "ARTICLE I"),
            ("heading", "DUTIES"), ("paragraph", "1.1 Position. The Execut"), ("page_artifact", "1"),
            ("paragraph", "they are consistent with"), ("heading", "SECTION 2. COMPENSATION."),
            ("paragraph", "The Company shall pay th"), ("page_artifact", "2")])
        self.assertEqual(dict(document.blocks[3].signals), {"underline": True})
        self.assertEqual(dict(document.blocks[4].signals), {"printed_lines": 3})
        self.assertEqual(clean(document, EX10), {})
        narrative = loader.exhibit_narrative(Document.of(f"{BASE}/ex10-1.txt", "ex10-1.txt", EX10, FilingId(CIK, ACCESSION)), "EX-10.1")
        self.assertEqual(passage_problems(narrative.result, narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
        joined = next(p for p in narrative.result.blocks if p.text.startswith("1.1"))
        self.assertTrue(joined.text.endswith("so long as they are consistent with the position of a chief financial officer."))
        self.assertEqual(narrative.result.page_artifacts, 2)
        self.assertEqual(narrative.notes, ())

    def test_repeated_signature_labels_are_content_and_a_running_header_is_not(self):
        page = (b"Acme Credit Agreement\n\nThe %s named below agrees to the terms of this Agreement and signs it here.\n\n"
                b"                                    %s\n\n                                    By:\n"
                b"                                    Title:\n")
        raw = b"<PAGE>\n".join(page % (name, name.upper()) for name in (b"Agent", b"Arranger", b"Lender", b"Issuer", b"Trustee"))
        document = read(raw, "ex10-1.txt")
        artifacts = {b.text for b in document.blocks if b.block_type == "page_artifact"}
        self.assertEqual(artifacts, {"Acme Credit Agreement"})
        self.assertEqual(sum(b.text in {"By:", "Title:"} for b in document.blocks), 10)
        self.assertEqual(clean(document, raw), {})

    def test_a_paragraph_split_by_a_bare_page_break_is_one_block(self):
        raw = (b"<PAGE>\n    1.1  Position.  The Executive shall serve as Chief Financial Officer of the\n"
               b"Company, with such duties as the Board may assign to the Executive from time\n\n\n<PAGE>\n\n"
               b"to time.  The Executive shall devote full time to the business of the Company.\n\n<PAGE>\n"
               b"The Company shall pay the Executive a base salary of $500,000 per year.\n")
        document = read(raw, "ex10-1.txt")
        self.assertEqual([(b.block_type, b.text.split()[-1], dict(b.signals)) for b in document.blocks], [
            ("paragraph", "Company.", {"printed_lines": 3, "across_page_break": True}), ("paragraph", "year.", {})])
        self.assertEqual(clean(document, raw), {})
        narrative = loader.exhibit_narrative(Document.of(f"{BASE}/ex10-1.txt", "ex10-1.txt", raw, FilingId(CIK, ACCESSION)), "EX-10.1")
        self.assertEqual(passage_problems(narrative.result, narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
        self.assertIn("from time to time. The Executive", narrative.result.blocks[0].text)

    def test_a_list_entry_split_by_page_numbers_is_one_block_without_them(self):
        raw = (b"Key provisions of these agreements, which the parties will sign at closing, will include:\n\n"
               b"         -        Acme will lease the aircraft from the Owner at a fair market rental\n"
               b"                  rate based on 1% of the purchase price per month, with\n\n\n"
               b"                                     - 2 -\n<PAGE>   3\n\n"
               b"                  certain costs passed through on a shared basis, subject to a\n"
               b"                  minimum required rent equal to 50% usage by Acme.\n\n"
               b"         -        Acme will pay applicable sales and use taxes attributable to\n"
               b"                  its usage of the aircraft.\n")
        document = read(raw, "ex10-1.txt")
        self.assertEqual([(b.block_type, b.text[-12:], dict(b.signals)) for b in document.blocks], [
            ("paragraph", "ill include:", {}), ("list_item", "age by Acme.", {"printed_lines": 4, "across_page_number": True}),
            ("list_item", "he aircraft.", {"printed_lines": 2})])
        self.assertEqual(clean(document, raw), {})
        self.assertEqual(sorted(raw[e.start:e.end] for e in document.excluded), [b"-", b"-", b"2", b"3", b"<PAGE>"])
        narrative = loader.exhibit_narrative(Document.of(f"{BASE}/ex10-1.txt", "ex10-1.txt", raw, FilingId(CIK, ACCESSION)), "EX-10.1")
        self.assertEqual(passage_problems(narrative.result, narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
        self.assertIn("per month, with certain costs passed through", narrative.result.blocks[1].text)
        capital = raw.replace(b"certain costs", b"Certain costs")
        self.assertEqual([b.block_type for b in read(capital, "ex10-1.txt").blocks],
                         ["paragraph", "list_item", "page_artifact", "page_artifact", "paragraph", "list_item"])

    def test_a_roman_page_number_with_a_period_or_dashes_is_a_page_artifact_where_page_numbers_sit(self):
        contents = (b"                          TABLE OF CONTENTS\n\n<TABLE>\n"
                    b"      1.1  Defined Terms..............................................     1\n"
                    b"      1.2  Accounting Terms...........................................     9\n</TABLE>\n\n\n"
                    b"                                 %s\n<PAGE>\n\n"
                    b"      The Lenders have agreed to make the Loans on the terms set out below.\n")
        for number in (b"i.", b"iv.", b"- ii -"):
            blocks = read(contents % number, "ex10-1.txt").blocks
            self.assertEqual([(b.block_type, b.text) for b in blocks][2], ("page_artifact", number.decode()))
            self.assertEqual(clean(read(contents % number, "ex10-1.txt"), contents % number), {})
        listed = (b"The Borrower shall deliver each of the following:\n\n"
                  b"     iv.\n\n"
                  b"a certificate of its Secretary as to the resolutions of its board.\n\n"
                  b"     v.\n\n"
                  b"an opinion of its counsel in the form of Exhibit C.\n\n"
                  b"The Agent shall notify the Lenders of each delivery.\n\n"
                  b"The Borrower shall pay all fees on the Closing Date.\n")
        self.assertEqual([(b.block_type, b.text) for b in read(listed, "ex10-1.txt").blocks][3], ("paragraph", "v."))
        raw = (b"   THIS AGREEMENT made and entered into effective the __________________________\n\n"
               b"day of ________________ , 20__, by and between Acme Corp and the Owner.\n\n"
               b"          (d) impose conditions for stock awards which do not extend the\n"
               b"          rights of the recipient,\n\n"
               b"to take into consideration the requirements of foreign laws.\n\n"
               b"c. The right to borrow against the Policy as provided in paragraphs 6(b) and\n"
               b"   6(c) below; and\n\n"
               b"d. The right to recover its net premium outlay as provided in paragraph 7.\n\n"
               b"         Acme Corp\n"
               b"         100 Acme Road\n"
               b"         Springfield, Illinois  60064\n\n"
               b"or to the Executive at the address on file.\n")
        document = read(raw, "ex10-1.txt")
        self.assertEqual([(b.text[:12], dict(b.signals).get("across_blank_line")) for b in document.blocks], [
            ("THIS AGREEME", True), ("(d) impose c", True), ("c. The right", None), ("d. The right", None), ("Acme Corp", None),
            ("100 Acme Roa", None), ("Springfield,", None), ("or to the Ex", None)])
        self.assertEqual(clean(document, raw), {})
        narrative = loader.exhibit_narrative(Document.of(f"{BASE}/ex10-1.txt", "ex10-1.txt", raw, FilingId(CIK, ACCESSION)), "EX-10.1")
        self.assertEqual(passage_problems(narrative.result, narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
        self.assertIn("effective the __________________________ day of", narrative.result.blocks[0].text)

    def test_a_centred_line_left_open_is_text_and_joins_its_passage_across_a_page_number(self):
        raw = (b"                  Use of any gender in the Plan will be deemed to include all\n"
               b"genders when appropriate, and use of the singular number will be deemed to\n"
               b"include the plural when appropriate, and vice versa in each instance.\n\n"
               b"                  The right of a Participant or a Beneficiary to receive\n\n\n<PAGE>   17\n\n"
               b"payments under the Plan may not be anticipated, alienated, sold or assigned.\n\n"
               b"                              ACME BANK N.V.,\n"
               b"                           as Syndication Agent\n")
        document = read(raw, "ex10-1.txt")
        self.assertEqual([(b.block_type, b.text[:12]) for b in document.blocks], [
            ("paragraph", "Use of any g"), ("text", "The right of"), ("page_artifact", "17"), ("paragraph", "payments und"),
            ("heading", "ACME BANK N."), ("heading", "as Syndicati")])
        self.assertEqual(clean(document, raw), {})
        narrative = loader.exhibit_narrative(Document.of(f"{BASE}/ex10-1.txt", "ex10-1.txt", raw, FilingId(CIK, ACCESSION)), "EX-10.1")
        self.assertEqual(passage_problems(narrative.result, narrative.documents), {k: [] for k in ("coverage", "text", "provenance", "structure")})
        self.assertIn("a Beneficiary to receive payments under the Plan", narrative.result.blocks[1].text)
        one_page = raw.replace(b"\n\n\n<PAGE>   17\n\n", b"\n\n")
        self.assertEqual([(b.block_type, b.text[:12], dict(b.signals).get("across_blank_line")) for b in read(one_page).blocks][1],
                         ("paragraph", "The right of", True))
        footer = raw.replace(b"                  The right of a Participant or a Beneficiary to receive\n\n\n<PAGE>   17\n\n",
                             b"                                 by and among\n\nii\n<PAGE>\n").replace(b"payments under", b"Payments under")
        self.assertEqual([(b.block_type, b.text[:12]) for b in read(footer, "ex10-1.txt").blocks][1:3],
                         [("heading", "by and among"), ("page_artifact", "ii")])

    def test_crlf_gives_the_same_blocks_at_shifted_spans(self):
        lf, crlf = read(EX10), read(EX10.replace(b"\n", b"\r\n"))
        self.assertEqual([(b.block_type, b.text) for b in lf.blocks], [(b.block_type, b.text) for b in crlf.blocks])
        self.assertEqual(clean(crlf, EX10.replace(b"\n", b"\r\n")), {})
        self.assertNotEqual([b.span.start for b in lf.blocks], [b.span.start for b in crlf.blocks])

    def test_a_lone_cr_ends_a_line(self):
        self.assertEqual([(line.start, line.text) for line in source_lines(b"a\rb\r\rc\r\nd\r\r\ne\x0cf", "utf-8")],
                         [(0, "a"), (2, "b"), (4, ""), (5, "c"), (8, "d"), (12, "e"), (14, "f")])
        paged = b"a\n\n\n\x0cb\nc\n\x0c\n2"
        cr, lf = (source_lines(raw, "utf-8") for raw in (paged.replace(b"\n", b"\r"), paged))
        self.assertEqual([(line.number, line.start, line.text, line.page_break) for line in cr],
                         [(line.number, line.start, line.text, line.page_break) for line in lf])
        lf, cr = read(EX10), read(EX10.replace(b"\n", b"\r"))
        self.assertEqual([(b.block_type, b.text, b.span) for b in lf.blocks], [(b.block_type, b.text, b.span) for b in cr.blocks])
        self.assertEqual(clean(cr, EX10.replace(b"\n", b"\r")), {})
        doubled = EX10.replace(b"\n", b"\r\r\n")
        self.assertEqual([(b.block_type, b.text) for b in read(doubled).blocks], [(b.block_type, b.text) for b in lf.blocks])
        self.assertEqual(clean(read(doubled), doubled), {})

    def test_latin1_bytes(self):
        document = read(LATIN1)
        self.assertEqual(document.encoding, "cp1252")
        self.assertEqual([b.text for b in document.blocks], ["EXHIBIT 21", "Société Générale Acme S.A.",
                                                             "Acme München GmbH", "Acme España S.L."])
        self.assertEqual(clean(document, LATIN1), {})

    def test_identifiers_are_deterministic_and_carry_the_ruleset(self):
        first, second = read(EX21), read(EX21)
        self.assertEqual(TEXT_RULESET, "plaintext_v5")
        self.assertEqual(first.digest, second.digest)
        self.assertEqual([b.block_id for b in first.blocks], [b.block_id for b in second.blocks])
        for block in first.blocks:
            self.assertEqual(block.block_id, block_id(first.content_sha256, TEXT_RULESET, block.span.start, block.span.end))
            self.assertNotEqual(block.block_id, block_id(first.content_sha256, RULESET, block.span.start, block.span.end))

    def test_invariants_catch_a_lost_block(self):
        document = read(EX21)
        broken = document.__class__(document.source, document.content_sha256, document.delivery_script_removed, document.ruleset,
                                    document.encoding, document.blocks[:-1], document.excluded, document.digest)
        self.assertTrue(all_problems(broken, EX21)["conservation"])

    def test_pdf_and_bad_role_are_refused(self):
        with self.assertRaises(LinkgraphError):
            read(b"%PDF-1.4 ...", "ex10-2.pdf")
        with self.assertRaises(LinkgraphError):
            extract_text(Document.of(f"{BASE}/ex21.txt", "ex21.txt", EX21, FilingId(CIK, ACCESSION)), role="primary_text")

    def test_html_path_is_unchanged(self):
        html = b"<html><body><p><b>EXHIBIT 21</b></p><p>Acme Holdings LLC, a Delaware company.</p></body></html>"
        document = extract(Document.of(f"{BASE}/ex21.htm", "ex21.htm", html, FilingId(CIK, ACCESSION)), role="exhibit")
        self.assertEqual(document.ruleset, "unstructured_v3")
        self.assertEqual(clean(document, html), {})
        with self.assertRaises(LinkgraphError):
            extract(Document.of(f"{BASE}/x.htm", "x.htm", b"Plain text with no markup.", FilingId(CIK, ACCESSION)), role="exhibit")


class FakeSec:
    def __init__(self):
        self.asked: list[str] = []

    def __call__(self, url, **_):
        self.asked.append(url)
        if url not in PAGES:
            raise LinkgraphError(f"HTTP 404 for {url}")
        return PAGES[url]


class ExhibitPathTest(unittest.TestCase):
    def setUp(self):
        loader.clear_cache()
        self.sec = FakeSec()
        patches = [mock.patch("linkgraph.sources.sec.transport.http_get", self.sec)]
        patches += [mock.patch(f"linkgraph.filing.{target}", return_value=dict(value)) for target, value in
                    (("resolve_entity", ENTITY), ("_filing", FILING))]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(loader.clear_cache)

    def test_names(self):
        self.assertEqual(loader.exhibit_names(INDEX, ("EX-10", "EX-21")), [("EX-10.1", "ex10-1.txt"), ("EX-21", "ex21.txt")])
        self.assertEqual(loader.exhibit_13_names(INDEX), [])

    def test_text_exhibits_load_and_a_pdf_is_named(self):
        loaded = loader.load_exhibits(FILING)
        self.assertEqual([(e.name, e.narrative.documents[0].ruleset) for e in loaded.exhibits],
                         [("ex21.txt", TEXT_RULESET), ("ex10-1.txt", TEXT_RULESET)])
        self.assertEqual(loaded.notes, ("exhibit ex10-2.pdf is a PDF document, which is not read: only HTML and plain-text exhibits are",))
        with self.assertRaisesRegex(LinkgraphError, "PDF document"):
            loader.load_exhibit(FILING, "ex10-2.pdf")

    def test_filing_load_never_reads_text(self):
        narrative = loader.load(FILING)
        self.assertEqual([d.source.name for d in narrative.documents], ["acme-10k.htm"])
        self.assertNotIn(f"{BASE}/ex13.txt", self.sec.asked)

    def test_tables_rows_and_citations(self):
        out = filing.exhibits(ACCESSION, "ACME", None, types=("EX-21",))
        ex21 = out["exhibits"][0]
        table = next(p for p in ex21["passages"] if p["kind"] == "table")
        self.assertEqual(ex21["tables"], [table["narrative_id"]])
        rows = filing.read_table(accession=ACCESSION, ticker="ACME", exhibit="ex21.txt", narrative_id=table["narrative_id"])
        self.assertEqual((rows["column_labels"], rows["rows"][0]), (["NAME", "JURISDICTION OF INCORPORATION", "OWNED"],
                                                                   ["Acme Holdings LLC", "Delaware", "100%"]))
        heading = ex21["passages"][1]["narrative_id"]
        with self.assertRaises(LinkgraphError):
            filing.read_table(accession=ACCESSION, ticker="ACME", exhibit="ex21.txt", narrative_id=heading)
        checked = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex21.txt", citations=[
            {"narrative_id": table["narrative_id"], "quote": "Acme Japan K.K"},
            {"narrative_id": table["narrative_id"], "quote": "Netherlands 100%"},
            {"narrative_id": ex21["passages"][-1]["narrative_id"], "quote": "considered in the aggregate, they would not constitute"},
            {"narrative_id": table["narrative_id"], "quote": "Acme Japan K.K. Delaware"}])
        self.assertEqual([c["verified"] for c in checked["citations"]], [True, True, True, False])

    def test_a_quote_across_a_page_break(self):
        contract = next(e for e in filing.exhibits(ACCESSION, "ACME", None, types=("EX-10",))["exhibits"])
        passage = next(p for p in contract["passages"] if p["text"].startswith("1.1"))
        checked = filing.verify_citations(accession=ACCESSION, ticker="ACME", exhibit="ex10-1.txt", citations=[
            {"narrative_id": passage["narrative_id"], "quote": "from time to time, so long as they are consistent with the position"}])
        self.assertTrue(checked["all_verified"])
        self.assertEqual(contract["tables"], [])


if __name__ == "__main__":
    unittest.main()
