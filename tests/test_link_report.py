"""The comparison of two links files."""

import unittest

from linkgraph.benchmarks.parsing.link_report import compare


def link(source, counterparty, quote, role="customer"):
    return {"source": source, "counterparty": counterparty, "quote": quote, "role": role}


class LinkReport(unittest.TestCase):
    def test_links_are_matched_with_whitespace_set_aside_and_counted_by_source(self):
        old = {"a_2020": {"links": [link("text", "Apple Inc.", "Sales to Apple Inc. were 25%"), link("table", "Samsung", "Samsung 10 %"),
                                    link("ex21", "Acme Ltd.", "Acme Ltd. Delaware", "subsidiary")]},
               "b_2020": {"links": [link("text", "Intel", "Intel was 12%")]}}
        new = {"a_2020": {"links": [link("text", "Apple Inc.", "Sales to  Apple Inc. were 25%"), link("table", "Samsung", "Samsung 10%"),
                                    link("ex21", "Acme Ltd.", "Acme Ltd. | Delaware", "subsidiary"), link("ex21", "Name", "Name Jurisdiction", "subsidiary")]},
               "b_2020": {"links": [link("text", "Intel", "Intel was 12%")]}}
        report = compare(old, new)
        self.assertEqual(report["filings"], {"same": 1, "different": 1, "only_old": 0, "only_new": 0})
        self.assertEqual(report["by_source"]["text"], {"new": 2, "old": 2, "same": 2})
        self.assertEqual(report["by_source"]["table"], {"new": 1, "old": 1, "same": 1})
        self.assertEqual(report["by_source"]["ex21"], {"counterparties_gained": 1, "gained": 2, "lost": 1, "new": 2, "old": 1})
        self.assertEqual(report["examples"]["ex21_lost"][0]["counterparty"], "AcmeLtd.")

    def test_a_filing_in_one_file_only_is_counted_apart(self):
        report = compare({"a": {"links": []}}, {"b": {"links": []}})
        self.assertEqual(report["filings"], {"same": 0, "different": 0, "only_old": 1, "only_new": 1})


if __name__ == "__main__":
    unittest.main()
