"""The SEC filing index: a field missing from SEC's submissions file, and a CIK whose file cannot be read, are said."""

import unittest
from unittest import mock

from linkgraph.core.errors import LinkgraphError
from linkgraph.sources.sec import filings

CIK = "0000320193"
RECENT = {"form": ["10-K", "8-K"], "accessionNumber": ["0000320193-25-000001", "0000320193-25-000002"],
          "primaryDocument": ["a10k.htm", "a8k.htm"], "filingDate": ["2025-10-31", "2025-11-03"],
          "reportDate": ["2025-09-27", ""], "acceptanceDateTime": ["", ""], "isXBRL": [1, 0], "isInlineXBRL": [1, 0],
          "items": ["", "2.02"], "size": [1, 2], "primaryDocDescription": ["10-K", "8-K"]}


def submissions(recent, files=()):
    return {"tickers": ["AAPL"], "name": "Apple Inc.", "filings": {"recent": recent, "files": list(files)}}


class Columns(unittest.TestCase):
    def listed(self, pages):
        with mock.patch.object(filings._transport, "http_get_json", side_effect=pages):
            return filings.list_filings(CIK, limit=0)

    def test_every_column_present_reads_with_no_warning(self):
        with self.assertNoLogs("linkgraph.sources.sec"):
            rows = self.listed([submissions(RECENT)])
        self.assertEqual([row["accession"] for row in rows], ["0000320193-25-000002", "0000320193-25-000001"])

    def test_a_missing_column_is_blank_and_said_once_for_all_pages(self):
        recent = {name: values for name, values in RECENT.items() if name != "reportDate"}
        older = {**recent, "accessionNumber": ["0000320193-24-000001", "0000320193-24-000002"]}
        pages = [submissions(recent, [{"name": "CIK0000320193-submissions-001.json"}]), older]
        with self.assertLogs("linkgraph.sources.sec", "WARNING") as logged:
            rows = self.listed(pages)
        self.assertEqual({row["report_date"] for row in rows}, {""})
        self.assertEqual(len(logged.records), 1)
        self.assertIn("reportDate", logged.output[0])

    def test_a_column_of_the_wrong_length_is_said(self):
        with self.assertLogs("linkgraph.sources.sec", "WARNING") as logged:
            rows = self.listed([submissions({**RECENT, "isXBRL": [1]})])
        self.assertEqual({row["is_xbrl"] for row in rows}, {False})
        self.assertIn("isXBRL", logged.output[0])


class Entity(unittest.TestCase):
    def test_a_cik_whose_file_cannot_be_read_is_blank_and_said(self):
        with mock.patch.object(filings._transport, "http_get_json", side_effect=LinkgraphError("HTTP 404")), \
                self.assertLogs("linkgraph.sources.sec", "WARNING") as logged:
            found = filings.resolve_entity(cik="320193")
        self.assertEqual(found, {"cik": CIK, "ticker": "", "company_name": ""})
        self.assertIn("HTTP 404", logged.output[0])

    def test_a_cik_is_resolved_from_its_file(self):
        with mock.patch.object(filings._transport, "http_get_json", return_value=submissions(RECENT)):
            self.assertEqual(filings.resolve_entity(cik="320193"), {"cik": CIK, "ticker": "AAPL", "company_name": "Apple Inc."})


if __name__ == "__main__":
    unittest.main()
