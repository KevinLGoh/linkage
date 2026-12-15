"""One question asked across a company's linked filers: who is asked, which filing is read, and that nothing later than the
cutoff is used."""

import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from linkgraph.questions import neighbours
from linkgraph.store import Store
from linkgraph.store.export import edges
from linkgraph.store.temporal import Provenance

INGESTED = datetime(2026, 11, 27, tzinfo=timezone.utc)


def at(year: int) -> datetime:
    return datetime(year, 2, 20, 21, 30, tzinfo=timezone.utc)


def slot(anchor: str, year: int, accession: str, cik: str = "123") -> dict:
    return {"anchor": anchor, "accession": accession, "cik": cik, "company": anchor.upper(),
            "documents": [{"type": "10-K", "url": f"https://www.sec.gov/{accession}.htm"}]}


class NeighboursTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = Store()
        for document, year in (("nvidia_2020", 2020), ("rambus_2019", 2019), ("rambus_2021", 2021), ("amd_2020", 2020)):
            self.store.document(document, at(year), at(year), INGESTED, True)
        self.claim("business:rambus", "business:nvidia", "supplies_to", "rambus_2019", "customer")
        self.claim("business:amd", "business:nvidia", "competes_with", "amd_2020", "competitor")
        self.claim("name:tsmc", "business:nvidia", "supplies_to", "nvidia_2020", "supplier")
        self.claim("business:nvidia", "name:sub", "owns", "nvidia_2020", "subsidiary")
        self.slots = {"nvidia_2020": slot("nvidia", 2020, "n-20"), "rambus_2019": slot("rambus", 2019, "r-19"),
                      "rambus_2021": slot("rambus", 2021, "r-21"), "amd_2020": slot("amd", 2020, "a-20", "777")}
        self.available = dict(self.store.db.execute("SELECT id, available_at FROM documents").fetchall())

    def claim(self, source: str, target: str, type: str, document: str, role: str) -> None:
        relationship = self.store.relationship(source, target, type)
        self.store.assert_(relationship, document, "asserts", "quote", provenance=Provenance(method="text", role=role,
                                                                                          source_status="current", source_check=True))

    def related(self, year: int) -> dict[str, list[str]]:
        return neighbours.relations_of(edges(self.store, at(year), include_prose=True), "business:nvidia", neighbours.TYPES, ["active", "stale"])

    def test_linked_companies_and_their_relation(self) -> None:
        self.assertEqual(self.related(2022), {"business:amd": ["competitor"], "business:rambus": ["supplier"], "name:tsmc": ["supplier"]})

    def test_the_latest_filing_public_by_the_cutoff_is_read(self) -> None:
        self.assertEqual(neighbours.latest_filings(self.slots, self.available, at(2020))["business:rambus"].accession, "r-19")
        self.assertEqual(neighbours.latest_filings(self.slots, self.available, at(2022))["business:rambus"].accession, "r-21")
        self.assertNotIn("business:rambus", neighbours.latest_filings(self.slots, self.available, at(2018)))

    def test_each_filer_is_asked_once_and_failures_are_reported(self) -> None:
        asked, lock = [], threading.Lock()

        def ask(*, accession: str, cik: str, question: str, limit: int) -> dict:
            with lock:
                asked.append(accession)
            if accession == "a-20":
                raise RuntimeError("index not found")
            return {"evidence": [{"quote": f"{accession} says inventory rose"}], "notes": []}

        filings = neighbours.latest_filings(self.slots, self.available, at(2022))
        answers, unfiled = neighbours.ask_around("business:nvidia", self.related(2022), filings, "inventory", ask=ask, jobs=3)
        self.assertEqual(sorted(asked), ["a-20", "n-20", "r-21"])
        self.assertEqual([(a.node, a.side) for a in answers],
                         [("business:nvidia", "own"), ("business:amd", "neighbour"), ("business:rambus", "neighbour")])
        self.assertEqual(answers[1].error, "RuntimeError: index not found")
        self.assertEqual(answers[2].evidence, [{"quote": "r-21 says inventory rose"}])
        self.assertEqual(unfiled, ["name:tsmc"])

    def test_a_quote_repeated_in_one_filing_is_given_once(self) -> None:
        def ask(*, accession: str, cik: str, question: str, limit: int) -> dict:
            quotes = ["Due to lengthy lead times, we order early.", "Due to lengthy  lead times, we order early.", "Inventory rose.", "Extra."]
            return {"evidence": [{"quote": quote} for quote in quotes[:limit]], "notes": []}

        filings = neighbours.latest_filings(self.slots, self.available, at(2022))
        answers, _ = neighbours.ask_around("business:nvidia", {}, filings, "lead times", ask=ask, limit=2)
        self.assertEqual([record["quote"] for record in answers[0].evidence], ["Due to lengthy lead times, we order early.", "Inventory rose."])
        self.assertIn("1 passage left out because it repeats a quote already given", answers[0].notes)

    def test_a_form_15_after_the_last_10k_makes_a_former_filer(self) -> None:
        amd = neighbours.latest_filings(self.slots, self.available, at(2024))["business:amd"]
        history = lambda *filed: [{"cik": "777", "filings": {"recent": {"form": [f for f, _ in filed], "filingDate": [d for _, d in filed]}}}]
        stopped = neighbours.deregistrations(history(("10-K", "2020-02-20"), ("15-12G", "2021-03-01")))
        self.assertEqual(neighbours.former_status(amd, stopped, at(2024)), neighbours.Former("2021-03-01", "Form 15-12G filed 2021-03-01"))
        self.assertIsNone(neighbours.former_status(amd, stopped, at(2021)), "not yet deregistered at the cutoff")
        earlier = neighbours.deregistrations(history(("15-12G", "2019-01-01"), ("10-K", "2020-02-20")))
        self.assertIsNone(neighbours.former_status(amd, earlier, at(2024)), "a Form 15 before the 10-K was followed by filing again")
        never = neighbours.deregistrations(history(("10-K", "2020-02-20")))
        self.assertIsNone(neighbours.former_status(amd, never, at(2024)), "a saved history with no Form 15 is not a former filer")
        unknown = neighbours.former_status(amd, {}, at(2024))
        self.assertIsNone(unknown.since)
        self.assertIn("no SEC history is saved", unknown.basis)
        self.assertIsNone(neighbours.former_status(amd, {}, at(2020)), "a recent 10-K with no history is still current")

    def test_a_former_filer_is_named_but_not_asked_unless_included(self) -> None:
        asked = []
        ask = lambda **kw: asked.append(kw["accession"]) or {"evidence": [], "notes": []}
        filings = neighbours.latest_filings(self.slots, self.available, at(2022))
        former = {"business:amd": neighbours.Former("2021-03-01", "Form 15-12G filed 2021-03-01")}
        answers, _ = neighbours.ask_around("business:nvidia", self.related(2022), filings, "inventory", ask=ask, jobs=1, former=former)
        self.assertNotIn("a-20", asked)
        self.assertEqual(answers[1].former, former["business:amd"])
        asked.clear()
        neighbours.ask_around("business:nvidia", self.related(2022), filings, "inventory", ask=ask, jobs=1, former=former, include_former=True)
        self.assertIn("a-20", asked)

    def test_a_company_without_a_filing_by_the_cutoff_says_so(self) -> None:
        answers, _ = neighbours.ask_around("business:nvidia", {}, {}, "inventory", ask=mock.Mock())
        self.assertIsNone(answers[0].filing)
        self.assertIn("no filing", answers[0].error)

    def test_command_writes_the_report(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            db, manifest, out = Path(folder, "g.sqlite"), Path(folder, "m.json"), Path(folder, "r.json")
            self.store.db.commit()
            self.store.db.execute("VACUUM INTO ?", (str(db),))
            manifest.write_text(json.dumps({"slots": self.slots}))
            fake = lambda **kw: {"evidence": [{"quote": f"{kw['accession']}: inventory"}], "notes": []}
            with mock.patch.object(neighbours, "evidence", fake), mock.patch("sys.stdout"):
                code = neighbours.main(["--db", str(db), "--company", "nvidia", "--question", "inventory", "--cutoff", "2022-01-01",
                                        "--manifest", str(manifest), "--out", str(out), "--no-semantic", "--submissions", folder])
            self.assertEqual(code, 0)
            result = json.loads(out.read_text())
            self.assertEqual([a["filing"]["accession"] for a in result["answers"]], ["n-20", "a-20", "r-21"])
            self.assertEqual(result["linked_without_filings"], ["name:tsmc"])
            self.assertEqual([a["evidence"] for a in result["answers"]][2], [{"quote": "r-21: inventory"}])
            self.assertTrue(all(a["error"] is None for a in result["answers"]))
            self.assertEqual([a["filing"]["older_than_stale_window"] for a in result["answers"]], [True, True, False])


if __name__ == "__main__":
    unittest.main()
