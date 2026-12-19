"""Choosing and pinning an anchor's 10-Qs, 8-Ks and foreign issuers' reports. Nothing is fetched."""

from __future__ import annotations

import unittest

from linkgraph.annotation import fetch_forms as ff
from linkgraph.annotation.fetch_semis import Anchor

ANCHOR = Anchor("acme", "anchor", "0000000001", "ACME")
ENTITY = {"cik": "0000000001", "company_name": "ACME CORP", "ticker": "ACME"}


def filing(form: str, day: str, accession: str, document: str = "doc.htm", amendment: bool = False) -> dict:
    return {"form": form, "filing_date": day, "accession": accession, "primary_document": document, "is_amendment": amendment,
            "report_date": day, "acceptance_datetime": f"{day}T21:00:00.000Z", "is_inline_xbrl": False}


class SelectTest(unittest.TestCase):
    def test_originals_of_the_forms_in_the_years_oldest_first(self) -> None:
        filings = [filing("8-K", "2024-05-01", "a-3"), filing("10-Q", "2024-02-01", "a-2"), filing("10-Q", "2008-02-01", "a-1"),
                   filing("10-Q/A", "2024-03-01", "a-4", amendment=True), filing("8-K", "2024-06-01", "a-5", "doc.pdf"),
                   filing("10-K", "2024-01-01", "a-6"), filing("S-8", "2024-01-01", "a-7")]
        chosen = ff.select(filings, ("10-Q", "8-K"), (2009, 2026))
        self.assertEqual([f["accession"] for f in chosen], ["a-2", "a-3"])

    def test_a_slot_names_the_anchor_form_and_accession(self) -> None:
        slot = ff.slot_of("acme_corp", filing("10-Q", "2024-02-01", "0000000001-24-000002"))
        self.assertEqual(slot.rsplit("_", 1)[0], "acme_corp")
        self.assertEqual(ff.slot_of("acme", filing("10-Q", "2024-02-01", "0000000001-24-000002")),
                         "acme_10q-0000000001-24-000002")


class AnchorsTest(unittest.TestCase):
    def test_every_bundled_set_is_taken(self) -> None:
        from linkgraph.annotation.fetch_semis import ANCHOR_SETS
        keys = [a.key for a in ff.all_anchors()]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(set(keys), {a.key for anchors in ANCHOR_SETS.values() for a in anchors})


class EntryTest(unittest.TestCase):
    def test_a_current_report_brings_its_ex99_exhibits_and_a_40f_every_document(self) -> None:
        exhibits = lambda cik, accession: [{"name": "doc.htm", "type": "40-F"}, {"name": "ex1.htm", "type": "EX-1"},
                                           {"name": "ex99.htm", "type": "EX-99.1"}, {"name": "a-4.txt", "type": ""}]
        report = ff.entry(ANCHOR, ENTITY, filing("8-K", "2024-05-01", "a-3"), exhibits)
        self.assertEqual([d["name"] for d in report["documents"]], ["doc.htm", "ex99.htm"])
        annual = ff.entry(ANCHOR, ENTITY, filing("40-F", "2024-03-01", "a-4"), exhibits)
        self.assertEqual([d["name"] for d in annual["documents"]], ["doc.htm", "ex1.htm", "ex99.htm"],
                         "a 40-F only wraps its exhibits, whatever their numbers")
        foreign = ff.entry(ANCHOR, ENTITY, filing("20-F", "2024-03-01", "a-5"), exhibits)
        self.assertEqual([d["name"] for d in foreign["documents"]], ["doc.htm"])
        quarterly = ff.entry(ANCHOR, ENTITY, filing("10-Q", "2024-05-01", "a-2"), exhibits)
        self.assertEqual([d["name"] for d in quarterly["documents"]], ["doc.htm"])
        self.assertEqual((quarterly["slot"], quarterly["form"], quarterly["cik"]), ("acme_10q-a-2", "10-Q", "0000000001"))


if __name__ == "__main__":
    unittest.main()
