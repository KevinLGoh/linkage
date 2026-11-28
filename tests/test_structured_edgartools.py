"""The edgartools adapter: what it refuses without the library, and, where edgartools is installed at the pinned
version, what it reads from text alone. The second half is skipped elsewhere."""

import importlib.util
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.parsing import build_index
from linkgraph.parsing.tree import document_text
from linkgraph.structured import compare_facts, edgartools, sections, tables

from .test_structured_sections import ITEMS, filing_html

ROOT = Path(__file__).resolve().parent.parent


def _installed() -> bool:
    if importlib.util.find_spec("edgar") is None:
        return False
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("edgartools") == edgartools.PINNED_VERSION
    except PackageNotFoundError:
        return False


INLINE = """<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
 xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:us-gaap="http://fasb.org/us-gaap/2025"
 xmlns:iso4217="http://www.xbrl.org/2003/iso4217" xmlns:ixt="http://www.xbrl.org/inlineXBRL/transformation/2020-02-12">
<body><div style="display:none"><ix:header><ix:resources>
<xbrli:context id="c-1"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier></xbrli:entity>
<xbrli:period><xbrli:startDate>2025-01-01</xbrli:startDate><xbrli:endDate>2025-12-31</xbrli:endDate></xbrli:period></xbrli:context>
<xbrli:context id="c-2"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier></xbrli:entity>
<xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
</ix:resources></ix:header></div>
<p>Revenue was <ix:nonFraction name="us-gaap:Revenues" contextRef="c-1" unitRef="usd" id="f-1" decimals="-6" scale="6"
 format="ixt:num-dot-decimal">1,234</ix:nonFraction> million, and cash was <ix:nonFraction name="us-gaap:Cash" contextRef="c-2"
 unitRef="usd" id="f-2" decimals="-6" scale="6" format="ixt:num-dot-decimal">56</ix:nonFraction> million.</p>
</body></html>"""

SUBMISSION = """<SEC-DOCUMENT>0000000001-26-000001.txt : 20260130
<SEC-HEADER>0000000001-26-000001.hdr.sgml : 20260130
<ACCEPTANCE-DATETIME>20260130160132
ACCESSION NUMBER:		0000000001-26-000001
CONFORMED SUBMISSION TYPE:	10-K
PUBLIC DOCUMENT COUNT:		2
CONFORMED PERIOD OF REPORT:	20251231
FILED AS OF DATE:		20260130
DATE AS OF CHANGE:		20260130

FILER:

	COMPANY DATA:
		COMPANY CONFORMED NAME:			Example Devices Inc
		CENTRAL INDEX KEY:			0000000001
		STANDARD INDUSTRIAL CLASSIFICATION:	SEMICONDUCTORS & RELATED DEVICES [3674]
		STATE OF INCORPORATION:			DE
		FISCAL YEAR END:			1231

	FILING VALUES:
		FORM TYPE:		10-K
		SEC ACT:		1934 Act
		SEC FILE NUMBER:	001-00001
		FILM NUMBER:		26000001

	FORMER COMPANY:
		FORMER CONFORMED NAME:	EXAMPLE MICRO INC
		DATE OF NAME CHANGE:	20010402
</SEC-HEADER>
<DOCUMENT>
<TYPE>10-K
<SEQUENCE>1
<FILENAME>example-10k.htm
<DESCRIPTION>10-K
<TEXT>
<html><body><p>Annual report.</p></body></html>
</TEXT>
</DOCUMENT>
<DOCUMENT>
<TYPE>EX-21.1
<SEQUENCE>2
<FILENAME>example-ex211.htm
<DESCRIPTION>SUBSIDIARIES
<TEXT>
<html><body><p>Example Devices Ltd, Ireland</p></body></html>
</TEXT>
</DOCUMENT>
</SEC-DOCUMENT>
"""


class WithoutTheLibrary(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        environment = mock.patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        for variable in ("EDGAR_LOCAL_DATA_DIR", "EDGAR_CACHE_DIR"):
            os.environ.pop(variable, None)
        cache = mock.patch.object(edgartools._cache, "CACHE_DIR", Path(self.directory.name))
        cache.start()
        self.addCleanup(cache.stop)

    def library(self, **attributes):
        return mock.patch.object(edgartools.importlib, "import_module", return_value=types.SimpleNamespace(**attributes))

    def test_importing_the_package_does_not_import_edgartools(self):
        code = "import sys, linkgraph.structured.edgartools, linkgraph.structured.sections, linkgraph.structured.compare_facts; sys.exit('edgar' in sys.modules)"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], cwd=ROOT).returncode, 0)

    def test_a_missing_library_is_refused_with_the_pin(self):
        with mock.patch.object(edgartools.importlib, "import_module", side_effect=ImportError("No module named 'edgar'")):
            with self.assertRaisesRegex(LinkgraphError, "edgartools==6.4.0"):
                edgartools.version()

    def test_another_version_is_refused(self):
        with self.library(__version__="6.5.0"), self.assertRaisesRegex(LinkgraphError, "pinned to 6.4.0"):
            edgartools.version()

    def test_its_directories_default_to_the_projects_cache_and_are_made(self):
        with self.library(__version__=edgartools.PINNED_VERSION):
            self.assertEqual(edgartools.version(), edgartools.PINNED_VERSION)
        base = Path(self.directory.name) / "edgartools"
        self.assertEqual((os.environ["EDGAR_LOCAL_DATA_DIR"], os.environ["EDGAR_CACHE_DIR"]), (str(base / "data"), str(base / "cache")))
        self.assertTrue((base / "data").is_dir() and (base / "cache").is_dir())

    def test_a_directory_it_cannot_write_is_refused_before_the_library_runs(self):
        blocked = Path(self.directory.name) / "a-file"
        blocked.write_text("")
        os.environ["EDGAR_CACHE_DIR"] = str(blocked / "cache")
        with self.library(__version__=edgartools.PINNED_VERSION) as imported, self.assertRaisesRegex(LinkgraphError, "EDGAR_CACHE_DIR"):
            edgartools.version()
        imported.assert_not_called()

    def test_the_requirements_file_pins_the_version_the_adapter_accepts_and_its_dependencies_exactly(self):
        lines = (ROOT / "linkgraph" / "requirements-structured.txt").read_text().splitlines()
        requirements = [line for line in lines if line and not line.startswith("#")]
        self.assertEqual(requirements[0], f"edgartools=={edgartools.PINNED_VERSION}")
        pins = [re.fullmatch(r"([A-Za-z0-9_.\-]+)==(\d+(?:\.\d+)+)", line) for line in requirements[1:]]
        self.assertTrue(all(pins), requirements[1:])
        self.assertEqual(tuple(pin.group(1) for pin in pins), edgartools.PINNED_DEPENDENCIES)

    def test_the_dependency_versions_are_those_installed_and_none_for_one_that_is_not(self):
        def installed(name):
            if name != "lxml":
                raise edgartools.metadata.PackageNotFoundError(name)
            return "1.0"
        with mock.patch.object(edgartools.metadata, "version", side_effect=installed):
            found = dict(edgartools.dependency_versions())
        self.assertEqual(found, {name: "1.0" if name == "lxml" else None for name in edgartools.PINNED_DEPENDENCIES})

    def test_a_missing_library_is_the_one_refusal_of_its_own_type(self):
        with mock.patch.object(edgartools.importlib, "import_module", side_effect=ImportError("No module named 'edgar'")):
            with self.assertRaises(edgartools.NotInstalled):
                edgartools.version()
        with self.library(__version__="6.5.0"), self.assertRaises(LinkgraphError) as raised:
            edgartools.version()
        self.assertNotIsInstance(raised.exception, edgartools.NotInstalled)

    def test_a_section_without_the_private_extractor_is_an_error_not_a_missing_anchor(self):
        with self.assertRaisesRegex(LinkgraphError, "_section_extractor"):
            edgartools._anchor(object(), "part_i_item_1")
        self.assertIsNone(edgartools._anchor(types.SimpleNamespace(_section_extractor=None), "mda"))


@unittest.skipUnless(_installed(), f"needs edgartools=={edgartools.PINNED_VERSION}")
class WithTheLibrary(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.directory.cleanup)
        environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": f"{cls.directory.name}/data",
                                                   "EDGAR_CACHE_DIR": f"{cls.directory.name}/cache"})
        environment.start()
        cls.addClassCleanup(environment.stop)

    def setUp(self):
        def refused(*_, **__):
            raise AssertionError("edgartools tried to reach the network")
        for target, name in ((socket.socket, "connect"), (socket, "create_connection"), (socket, "getaddrinfo")):
            patch = mock.patch.object(target, name, refused)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_row_of_long_numbers_cannot_stall_the_section_extractor(self):
        # A row of western_digital_2020's 10-K. Unbounded, edgartools 6.4.0 does not finish matching it.
        row = "2021106 2022104 2023104 2024179 2025238 2026298 Total$1,029"
        edgartools.section_hints(filing_html().decode(), "10-K")
        from edgar.documents.extractors.toc_section_extractor import SECSectionExtractor
        pattern = SECSectionExtractor._CRUMB_LINE_RE
        started = time.perf_counter()
        self.assertIsNone(pattern.match(row))
        self.assertLess(time.perf_counter() - started, 1)
        for line, furniture in (("12", True), ("Table of Contents | 45", True), ("12345 678", True), ("back to top 12.", True),
                                ("Index to Financial Statements 7 8", True), ("Total 12", False), ("1 2 3 4 5 x", False)):
            self.assertEqual(bool(pattern.match(line)), furniture, line)

    def test_its_tables_join_the_index_and_only_the_roles_are_its_own(self):
        prose = "The Company sells widgets to customers in many markets, and the tables below name the largest of them. " * 2
        customers = ("<table><tr><th>Customer</th><th>2025</th><th>2024</th></tr><tr><td>Acme Ltd.</td><td>12%</td><td>11%</td></tr>"
                     "<tr><td>Bolt Inc.</td><td>10%</td><td>9%</td></tr></table>")
        hiding = ('<table><tr><td>Assets</td><td>2025</td><td>2024</td></tr><tr><td><span style="display:none">Total assets</span></td>'
                  "<td>1,372</td><td>1,532</td></tr><tr><td>Cash and equivalents</td><td>82</td><td>91</td></tr></table>")
        raw = f"<html><body><p>{prose}</p>{customers}<p>{prose}</p>{hiding}</body></html>".encode()
        index = build_index(raw, "document.htm")
        hints = edgartools.table_hints(document_text(raw), "10-K")
        self.assertEqual((hints.source, hints.version, len(hints.tables)), ("edgartools", edgartools.PINNED_VERSION, 2))
        joined = tables.join(index, hints)
        first, second = joined.tables
        self.assertEqual((first.method, first.row_roles), (tables.TEXT_UNIQUE, ("header", "body", "body")))
        # edgartools shows the label the filing hides; the index does not, and its rows are still found.
        self.assertIn("Totalassets", tables.alnum("".join(cell for row in hints.tables[1].body_rows + hints.tables[1].header_rows for cell in row)))
        self.assertEqual(second.method, tables.HIDDEN_TEXT)
        self.assertNotIn(tables.UNMATCHED, second.row_roles)
        self.assertEqual([cell.text for cell in index.tables[1].rows[1]], ["", "1,372", "1,532"])

    def test_the_contents_page_sections_come_with_their_anchors(self):
        hints = edgartools.section_hints(filing_html().decode(), "10-K")
        self.assertEqual((hints.source, hints.version, hints.form), ("edgartools", edgartools.PINNED_VERSION, "10-K"))
        self.assertEqual([(hint.detection_method, hint.anchor_id) for hint in hints.hints], [("toc", anchor) for _, _, anchor in ITEMS])
        self.assertEqual([sections.item_of(hint.name, "10-K") for hint in hints.hints], [number for number, _, _ in ITEMS])
        self.assertTrue(all(hint.opening.startswith(f"Item{number}") for hint, (number, _, _) in zip(hints.hints, ITEMS)))
        self.assertEqual(hints.dependencies, edgartools.dependency_versions())
        self.assertTrue(all(found for _, found in hints.dependencies))

    def test_a_document_joins_to_its_own_blocks_end_to_end(self):
        joined = sections.join_document(filing_html(), "x.htm", "10-K")
        self.assertEqual([(row.mapping_method, row.agreement) for row in joined.rows], [("anchor_text_confirmed", "same_block")] * 4)
        self.assertEqual((joined.source_version, joined.warnings), (edgartools.PINNED_VERSION, ()))
        self.assertEqual(joined.digest, sections.join_document(filing_html(), "x.htm", "10-K").digest)

    def test_a_filing_joins_through_the_loader_with_real_hints(self):
        from linkgraph.documents import loader
        from .test_structured_sections import RECORD, pages
        loader.clear_cache()
        self.addCleanup(loader.clear_cache)
        responses = pages()
        with mock.patch("linkgraph.sources.sec.transport.http_get", side_effect=lambda url, **_: responses[url]):
            joined = sections.join_filing(RECORD)
        self.assertEqual([(row.local_section, row.agreement) for row in joined.rows],
                         [("item_1", "same_block"), ("item_1a", "same_block"), ("item_7", "same_block"), ("item_8", "same_block")])
        self.assertEqual(joined.rows, sections.join_document(filing_html(), "x.htm", "10-K").rows)

    def test_inline_facts_are_plain_mappings_by_document(self):
        read = edgartools.inline_facts({"x.htm": INLINE})
        facts = read["facts"]["x.htm"]
        self.assertEqual((read["source"], read["version"]), ("edgartools", edgartools.PINNED_VERSION))
        self.assertEqual([(fact["element_id"], fact["concept"], fact["value"], fact["unit"]) for fact in facts],
                         [("f-1", "us-gaap:Revenues", "1234000000", "USD"), ("f-2", "us-gaap:Cash", "56000000", "USD")])
        self.assertEqual(facts[1]["context"]["instant"], "2025-12-31")

    def test_both_fact_readers_agree_on_a_small_document(self):
        report = compare_facts.compare_document(INLINE.encode(), "x.htm")
        self.assertEqual((report["paired"], report["only_local"], report["only_edgartools"]), (2, 0, 0))
        self.assertEqual(set(report["differences"].values()), {0})

    def test_a_submission_gives_the_filings_own_record(self):
        read = edgartools.submission(SUBMISSION)
        self.assertEqual((read["accession"], read["form"], read["filing_date"], read["period_of_report"]),
                         ("0000000001-26-000001", "10-K", "2026-01-30", "2025-12-31"))
        self.assertEqual(read["filers"], [{"cik": "0000000001", "name": "Example Devices Inc",
                                           "former_names": [{"name": "EXAMPLE MICRO INC", "changed": "20010402"}]}])
        self.assertEqual([(document["sequence"], document["type"], document["name"]) for document in read["documents"]],
                         [("1", "10-K", "example-10k.htm"), ("2", "EX-21.1", "example-ex211.htm")])


if __name__ == "__main__":
    unittest.main()
