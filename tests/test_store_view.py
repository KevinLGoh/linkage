"""The interactive view: snapshots that see only what was public at each cutoff, and a page no filing text can break out of."""

import io
import json
import re
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from linkgraph.store import Store
from linkgraph.store.temporal import STALE_AFTER, CheckOutcome, Provenance
from linkgraph.store.export import (_filer_label, _most_used, _share_tickers, _told_apart, adds_a_description, known_as, registrant_known,
                                     without_form)
from linkgraph.store.master import build as build_master
from linkgraph.store import view_pack
from linkgraph.store.view import (BUILT, PALETTE_SIZE, CentralColours, _lineage, aliases_of, default_cutoffs, spellings_of, successions_of, legal_forms_in,
                                  filings, main, most_linked_filer, page, payload, place_claims)

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
# The built viewer's shape, so these tests run without Node or a build.
TEMPLATE = Path(__file__).resolve().parent / "fixtures" / "viewer_page.html"
MARKERS = ("/*DATA*/", "<!--TITLE-->")
INGESTED = datetime(2026, 11, 27, tzinfo=timezone.utc)


def at(year: int, month: int = 2, day: int = 20) -> datetime:
    return datetime(year, month, day, 21, 30, tzinfo=timezone.utc)


def cutoff(year: int) -> datetime:
    return datetime(year, 1, 1, tzinfo=timezone.utc)


def held(html: str) -> dict:
    """The data a written page holds, as `payload` gave it."""
    return view_pack.unpack(json.loads(re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', html, re.S).group(1)))


def quotes(html: str) -> set[str]:
    return {claim["quote"] for claim in held(html)["claims"].values()}


class ShareTickers(unittest.TestCase):
    def test_a_long_alphabetical_list_that_never_shortens_the_name_is_of_notes(self):
        self.assertEqual(_share_tickers(["AMUB", "BDCX", "BDCZ"], "UBS AG"), [])
        self.assertEqual(_share_tickers(["GOOGL", "GOOG", "GOOGM"], "Alphabet Inc."), ["GOOGL", "GOOG"])
        self.assertEqual(_share_tickers(["LBTYA", "LBTYB", "LBTYK"], "Liberty Global Ltd."), ["LBTYA", "LBTYB"])


class Successions(unittest.TestCase):
    def test_only_another_business_that_stopped_filing_was_taken_over(self):
        ciks = SimpleNamespace(identifiers=[SimpleNamespace(scheme="cik", value=cik, entity_id=business) for cik, business in (
            ("1", "maker"), ("2", "maker"), ("3", "rival"), ("4", "bystander"))])
        event = {"successor_cik": "2", "filing_date": "2016-02-02", "candidates": [
            {"cik": "1", "deregistration": "2016-02-11"}, {"cik": "3", "deregistration": "2016-02-11"}, {"cik": "4"}]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "successions.json"
            self.assertEqual(successions_of(ciks, path), {})
            path.write_text(json.dumps({"ambiguous": [event]}), encoding="utf-8")
            self.assertEqual(successions_of(ciks, path), {"business:rival": {"id": "business:maker", "date": "2016-02-02"}})


class Built(unittest.TestCase):
    """NVIDIA's 2014 10-K names TSMC as its supplier and its 2016 10-K confirms it and adds Amkor; the 2016 filing also
    names Intel as a competitor and an Exhibit 21 subsidiary."""

    def setUp(self) -> None:
        self.store = Store()
        for document, year in (("nvidia_2014", 2014), ("nvidia_2016", 2016)):
            self.store.document(document, at(year), at(year), INGESTED, True)
        self.tsmc = self.store.relationship("name:tsmc", "business:nvidia", "supplies_to")
        self.amkor = self.store.relationship("name:amkor", "business:nvidia", "supplies_to")
        rival = self.store.relationship("business:nvidia", "name:intel", "competes_with")
        owned = self.store.relationship("business:nvidia", "name:nvidia-sub", "owns")
        self.early = self.claim(self.tsmc, "nvidia_2014", "We buy wafers from TSMC.", "supplier", "TSMC")
        self.late = self.claim(self.tsmc, "nvidia_2016", "TSMC still makes our wafers.", "supplier", "TSMC")
        self.claim(self.amkor, "nvidia_2016", "Amkor assembles our chips.", "supplier", "Amkor")
        self.claim(rival, "nvidia_2016", "We compete with Intel.", "competitor", "Intel")
        self.claim(owned, "nvidia_2016", "NVIDIA Sub Ltd.", "subsidiary", "NVIDIA Sub Ltd.")

    def claim(self, relationship: int, document: str, quote: str, role: str, counterparty: str) -> int:
        return self.store.assert_(relationship, document, "asserts", quote, provenance=Provenance(
            method="text", role=role, source_status="current", raw_issuer="NVIDIA CORP", raw_counterparty=counterparty,
            source_check=True))

    def build(self, **options) -> dict:
        return payload(self.store, [cutoff(2017), cutoff(2015)], method="louvain", **options)

    @staticmethod
    def edge(snapshot: dict, relationship: int) -> dict | None:
        return next((edge for edge in snapshot["edges"] if edge["id"] == relationship), None)


class PointInTimeTest(Built):
    def test_snapshots_run_in_time_order_whatever_order_the_cutoffs_are_given(self):
        self.assertEqual([s["cutoff"] for s in self.build()["snapshots"]],
                         ["2015-01-01T00:00:00+00:00", "2017-01-01T00:00:00+00:00"])

    def test_an_earlier_cutoff_cites_no_claim_from_a_later_filing(self):
        early, late = self.build()["snapshots"]
        self.assertEqual(self.edge(early, self.tsmc)["claims"], [self.early])
        self.assertEqual(self.edge(early, self.tsmc)["evidence_count"], 1)
        self.assertEqual(self.edge(late, self.tsmc)["claims"], [self.early, self.late])
        self.assertEqual(self.edge(late, self.tsmc)["evidence_count"], 2)

    def test_a_link_first_filed_later_is_absent_before_its_filing(self):
        early, late = self.build()["snapshots"]
        self.assertIsNone(self.edge(early, self.amkor))
        self.assertNotIn("name:amkor", {node["id"] for node in early["nodes"]})
        self.assertIsNotNone(self.edge(late, self.amkor))

    def test_status_is_the_stores_own_at_each_cutoff(self):
        stale = payload(self.store, [cutoff(2016)], method="louvain")["snapshots"][0]
        self.assertEqual(self.edge(stale, self.tsmc)["status"], "stale")     # 2014's claim is over 456 days old
        self.assertEqual(self.edge(self.build()["snapshots"][1], self.tsmc)["status"], "active")

    def test_each_claim_and_filing_is_stored_once_with_its_quote_and_dates(self):
        data = self.build(documents={"nvidia_2014": {"accession": "0001045810-14-000001", "url": "https://www.sec.gov/x"}})
        self.assertEqual(data["claims"][str(self.early)]["quote"], "We buy wafers from TSMC.")
        self.assertEqual(data["claims"][str(self.early)]["document_id"], "nvidia_2014")
        self.assertEqual(data["documents"]["nvidia_2014"]["accession"], "0001045810-14-000001")
        self.assertEqual(data["documents"]["nvidia_2014"]["available_at"], "2014-02-20T21:30:00+00:00")
        self.assertNotIn("url", data["documents"]["nvidia_2016"])


class FormEvidenceTest(unittest.TestCase):
    def test_places_press_release_quote_in_the_exhibit_and_defaults_to_primary(self):
        slot = "nvidia_8k-0001045810-24-000010"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            quote = "Contoso made wafers for us."
            (root / "release.htm").write_text(f"<p>{quote}</p>")
            (root / "current.htm").write_text("<p>The earnings release is attached.</p>")
            docs = [{"type": form, "path": path, "url": f"https://www.sec.gov/{path}"}
                    for form, path in (("EX-99.1", "release.htm"), ("8-K", "current.htm"))]
            manifest = root / "manifest.json"
            manifest.write_text(json.dumps({"slots": {slot: {"form": "8-K", "documents": docs}}}))
            known = filings([manifest])
            claims = {1: {"document_id": slot, "quote": quote, "method": "llm"},
                      2: {"document_id": slot, "quote": "Unlocated quote", "method": "llm"}}
            self.assertEqual(place_claims(claims, known), [])
        self.assertEqual(known[slot]["form"], "8-K")
        self.assertEqual(known[slot]["url"], docs[1]["url"])
        self.assertEqual((claims[1]["file"], claims[1]["located"]), (0, True))
        self.assertEqual((claims[2]["file"], claims[2]["located"]), (1, False))


class PassageLinkTest(Built):
    """Each claim links to its own document on sec.gov at its quote, with a selector checked against the saved copy."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        pages = {"nvidia_2014": "<p>We buy wafers from TSMC.</p>",
                 "nvidia_2016": "<p>TSMC still makes our wafers.</p><p>Amkor assembles our chips.</p><p>We compete with Intel.</p>"}
        slots = {}
        for slot, body in pages.items():
            (root / slot).mkdir()
            (root / slot / "10k.htm").write_text(f"<html><body>{body}</body></html>")
            (root / slot / "ex21.htm").write_text("<table><tr><td>NVIDIA Sub Ltd.</td><td>Delaware</td></tr></table>")
            slots[slot] = {"company": "NVIDIA CORP", "accession": f"acc-{slot}", "documents": [
                {"type": "EX-21", "url": f"https://www.sec.gov/{slot}/ex21.htm", "path": f"{slot}/ex21.htm"},
                {"type": "10-K", "url": f"https://www.sec.gov/{slot}/10k.htm", "path": f"{slot}/10k.htm"}]}
        (root / "manifest.json").write_text(json.dumps({"slots": slots}))
        self.known = filings([root / "manifest.json"])

    def tearDown(self) -> None:
        self.folder.cleanup()

    def test_a_text_claim_opens_the_10k_at_its_quote(self):
        data = payload(self.store, [cutoff(2017)], method="louvain", documents=self.known)
        claim = data["claims"][str(self.early)]
        files = data["documents"]["nvidia_2014"]["files"]
        self.assertEqual(files[claim["file"]], {"type": "10-K", "url": "https://www.sec.gov/nvidia_2014/10k.htm"})
        self.assertEqual(claim["fragment"], "text=We%20buy%20wafers%20from%20TSMC.")
        self.assertTrue(claim["located"])

    def test_an_exhibit_21_row_opens_the_ex21(self):
        data = payload(self.store, [cutoff(2017)], include_owns=True, method="louvain", documents=self.known)
        claim = next(c for c in data["owns"]["claims"].values() if c["quote"] == "NVIDIA Sub Ltd.")
        self.assertEqual(data["documents"]["nvidia_2016"]["files"][claim["file"]]["type"], "EX-21")
        self.assertTrue(claim["located"])

    def test_no_local_path_reaches_the_page(self):
        data = payload(self.store, [cutoff(2017)], method="louvain", documents=self.known)
        self.assertNotIn(self.folder.name, json.dumps(data))
        self.assertEqual(data["failures"], [])

    def test_a_quote_missing_from_the_saved_copy_is_marked_unchecked(self):
        (Path(self.folder.name) / "nvidia_2014" / "10k.htm").write_text("<p>Rewritten.</p>")
        claim = payload(self.store, [cutoff(2017)], method="louvain", documents=self.known)["claims"][str(self.early)]
        self.assertFalse(claim["located"])
        self.assertEqual(claim["fragment"], "text=We%20buy%20wafers%20from%20TSMC.")

    def test_worker_processes_give_the_same_links(self):
        one = payload(self.store, [cutoff(2017)], method="louvain", documents=self.known, jobs=1)["claims"]
        two = payload(self.store, [cutoff(2017)], method="louvain", documents=self.known, jobs=2)["claims"]
        self.assertEqual(one, two)


class TypesTest(Built):
    def test_owns_is_left_out_unless_asked_for(self):
        late = self.build()["snapshots"][1]
        self.assertEqual({edge["type"] for edge in late["edges"]}, {"supplies_to", "competes_with"})
        self.assertNotIn("owns", self.build()["types"])
        self.assertNotIn("owns", self.build())
        self.assertIn("owns", self.build(include_owns=True)["types"])

    def test_ownership_is_held_apart_and_changes_nothing_else_on_the_page(self):
        plain, with_owns = self.build(), self.build(include_owns=True)
        self.assertEqual(with_owns["snapshots"], plain["snapshots"])
        self.assertEqual(with_owns["claims"], plain["claims"])
        early, late = with_owns["owns"]["snapshots"]
        self.assertEqual(early, {"nodes": [], "edges": []})
        # NVIDIA is already in the snapshot, so only its subsidiary is added.
        self.assertEqual([node["id"] for node in late["nodes"]], ["name:nvidia-sub"])
        self.assertEqual([edge["type"] for edge in late["edges"]], ["owns"])
        self.assertEqual({str(claim) for edge in late["edges"] for claim in edge["claims"]}, set(with_owns["owns"]["claims"]))

    def test_communities_come_from_supply_links_alone(self):
        nodes = {node["id"]: node for node in self.build()["snapshots"][1]["nodes"]}
        self.assertIsNone(nodes["name:intel"]["community"])
        self.assertIsNone(nodes["name:intel"]["colour"])
        self.assertIsNotNone(nodes["name:tsmc"]["community"])
        self.assertEqual(nodes["business:nvidia"]["kind"], "issuer")
        self.assertEqual(nodes["name:tsmc"]["kind"], "counterparty")
        self.assertEqual(nodes["business:nvidia"]["label"], "NVIDIA")

    def test_each_community_is_described_by_its_filers_industries_and_traced_to_the_cutoff_before(self):
        industry = lambda at: {"business:nvidia": ("3674", "Semiconductors & Related Devices")}
        early, late = (snapshot["communities"] for snapshot in self.build(industry=industry)["snapshots"])
        self.assertEqual(len(late), 1)
        group = late[0]
        self.assertEqual((group["size"], group["with_industry"]), (3, 1))
        self.assertEqual(group["industries"], [["Semiconductors & Related Devices", 1]])
        self.assertEqual(group["central"][0], "business:nvidia")
        self.assertIn(self.tsmc, group["links"])
        self.assertEqual((group["from"], group["new"], group["split_with"]), ([[early[0]["colour"], 2]], 1, []))
        self.assertEqual(group["colour"], early[0]["colour"])

    def test_a_later_filing_changes_no_earlier_community(self):
        alone = payload(self.store, [cutoff(2015)], method="louvain")["snapshots"][0]
        with_later = self.build()["snapshots"][0]
        self.assertEqual((alone["communities"], alone["nodes"]), (with_later["communities"], with_later["nodes"]))

    def test_an_ended_supply_link_keeps_its_counterparty_out_of_every_community(self):
        gone = self.store.relationship("name:gone", "business:nvidia", "supplies_to")
        self.claim(gone, "nvidia_2014", "We bought from Gone Corp.", "supplier", "Gone")
        self.store.assert_(gone, "nvidia_2016", "terminates", "We no longer buy from Gone Corp.", provenance=Provenance(
            method="text", role="supplier", source_status="current", raw_issuer="NVIDIA CORP", raw_counterparty="Gone"))
        nodes = {node["id"]: node for node in self.build()["snapshots"][1]["nodes"]}
        self.assertEqual(self.edge(self.build()["snapshots"][1], gone)["status"], "ended")
        self.assertIsNone(nodes["name:gone"]["community"])

    def test_a_central_link_is_a_present_one_when_the_pair_also_has_an_ended_link(self):
        back = self.store.relationship("business:nvidia", "name:tsmc", "supplies_to")
        self.claim(back, "nvidia_2014", "We sold boards to TSMC.", "customer", "TSMC")
        self.store.assert_(back, "nvidia_2016", "terminates", "We no longer sell to TSMC.", provenance=Provenance(
            method="text", role="customer", source_status="current", raw_issuer="NVIDIA CORP", raw_counterparty="TSMC"))
        late = self.build()["snapshots"][1]
        self.assertEqual(self.edge(late, back)["status"], "ended")
        self.assertIn(self.tsmc, late["communities"][0]["links"])
        self.assertNotIn(back, late["communities"][0]["links"])


def registrant(anchor: str, cik: str, filed: str, identifier: str, company: str) -> dict:
    return {"anchor": anchor, "cik": cik, "identifier": identifier, "company": company, "accession": f"{cik}-{filed}",
            "filing_date": filed}


class AliasTest(Built):
    """A ticker is searched only while its own registrant files, and a name only once the evidence or EDGAR has it."""

    OLD_SANDISK, NEW_SANDISK, NVIDIA = "0001000180", "0002023554", "0001045810"

    def master(self):
        rows = [registrant("old_sandisk", self.OLD_SANDISK, "2010-02-20", "1000180", "SANDISK CORP"),
                registrant("old_sandisk", self.OLD_SANDISK, "2015-02-20", "1000180", "SANDISK CORP"),
                registrant("sandisk", self.NEW_SANDISK, "2025-08-20", "SNDK", "Sandisk Corp"),
                registrant("sandisk", self.NEW_SANDISK, "2026-08-20", "SNDK", "Sandisk Corp"),
                registrant("nvidia", self.NVIDIA, "2014-02-20", "NVDA", "NVIDIA CORP"),
                registrant("nvidia", self.NVIDIA, "2026-02-20", "NVDA", "NVIDIA CORP")]
        submissions = {self.OLD_SANDISK: {"name": "SANDISK CORP", "tickers": ["SNDK"]},
                       self.NVIDIA: {"name": "NVIDIA CORP /DE/",
                                     "formerNames": [{"name": "GRAPHICS HOLDINGS INC", "from": "2016-06-01", "to": "2016-12-01"}]}}
        manifest = {"slots": {f"{row['anchor']}_{row['filing_date']}": row for row in rows}}
        return build_master([manifest], submissions=submissions), submissions

    def test_a_ticker_two_companies_held_goes_to_the_one_filing_at_the_cutoff(self):
        master, submissions = self.master()
        early, late = (known_as(master, submissions, cutoff(year)) for year in (2013, 2027))
        self.assertEqual(early.get("business:old_sandisk"), (["SNDK"], []))
        self.assertNotIn("business:sandisk", early)
        self.assertEqual(late.get("business:sandisk"), (["SNDK"], []))
        self.assertNotIn("business:old_sandisk", late)

    def test_an_edgar_name_counts_only_from_its_start(self):
        master, submissions = self.master()
        self.assertEqual(known_as(master, submissions, cutoff(2015))["business:nvidia"], (["NVDA"], []))
        self.assertEqual(known_as(master, submissions, cutoff(2017))["business:nvidia"],
                         (["NVDA"], ["NVIDIA CORP", "GRAPHICS HOLDINGS INC"]))

    def test_each_cutoff_searches_only_the_names_filed_by_then(self):
        renamed = self.store.relationship("name:tsmc", "business:nvidia", "supplies_to")
        self.claim(renamed, "nvidia_2016", "Taiwan Semiconductor makes our wafers.", "supplier", "Taiwan Semiconductor Manufacturing")
        master, submissions = self.master()
        early, late = ({node["id"]: node for node in snapshot["nodes"]}
                       for snapshot in self.build(known=lambda at: known_as(master, submissions, at))["snapshots"])
        self.assertNotIn("aliases", early["name:tsmc"])
        self.assertNotIn("ticker", late["name:tsmc"])
        self.assertEqual(late["name:tsmc"]["aliases"], ["Taiwan Semiconductor Manufacturing"])
        self.assertEqual(early["business:nvidia"]["aliases"], ["NVDA"])
        self.assertEqual(early["business:nvidia"]["ticker"], "NVDA")
        # The current EDGAR name is the label, so only the former one is added.
        self.assertEqual(late["business:nvidia"]["aliases"], ["NVDA", "GRAPHICS HOLDINGS INC"])

    def test_a_registrant_outside_the_corpus_is_searched_by_its_ticker_and_edgar_names_from_their_start(self):
        submissions = {"0000320193": {"name": "Apple Inc.", "tickers": ["aapl"], "formerNames": [
            {"name": "APPLE INC", "from": "2007-01-10T00:00:00.000Z", "to": "2019-08-05T00:00:00.000Z"},
            {"name": "APPLE COMPUTER INC", "from": "1994-01-26T00:00:00.000Z", "to": "2007-01-04T00:00:00.000Z"}]}}
        apple = {"name:apple": "cik:0000320193"}
        self.assertEqual(registrant_known(apple, submissions, cutoff(2005)), {"name:apple": (["AAPL"], ["APPLE COMPUTER INC"])})
        self.assertEqual(registrant_known(apple, submissions, cutoff(2020)),
                         {"name:apple": (["AAPL"], ["Apple Inc.", "APPLE INC", "APPLE COMPUTER INC"])})
        self.assertEqual(registrant_known({"name:gone": "cik:0000000001"}, submissions, cutoff(2020)), {})

    def test_a_node_that_is_a_registrant_carries_its_cik(self):
        registrants = {cutoff(2015): {"name:tsmc": "cik:0001046179"},
                       cutoff(2017): {"name:tsmc": "cik:0001046179", "business:nvidia": "cik:0001045810"}}
        early, late = ({node["id"]: node for node in snapshot["nodes"]}
                       for snapshot in self.build(registrants=registrants.__getitem__)["snapshots"])
        self.assertEqual(early["name:tsmc"]["cik"], "0001046179")
        self.assertNotIn("cik", late["name:amkor"])
        self.assertEqual(late["business:nvidia"]["cik"], "0001045810")
        self.assertNotIn("cik", self.build()["snapshots"][0]["nodes"][0])

    def test_a_name_the_label_already_finds_is_left_out(self):
        self.assertEqual(aliases_of("Broadcom Inc.", ["AVGO"], ["Broadcom Ltd", "BROADCOM CORP /CA/", "Broadcom", "Avago Technologies"]),
                         ["AVGO", "Avago Technologies"])
        self.assertEqual(aliases_of("ON SEMICONDUCTOR CORP", ["ON"], ["ON Semi"]), ["ON"])


    def test_a_description_after_a_name_is_left_out_of_the_label_but_shown_as_a_spelling(self):
        for _ in range(2):
            self.claim(self.amkor, "nvidia_2016", "Amkor and its affiliates assemble our chips.", "supplier",
                       "Amkor and its affiliates")
        amkor = next(node for node in self.build()["snapshots"][1]["nodes"] if node["id"] == "name:amkor")
        self.assertEqual((amkor["label"], amkor["spellings"]), ("Amkor", ["Amkor and its affiliates"]))
        self.assertNotIn("more_spellings", amkor)

    def test_only_a_description_counts_as_one(self):
        for longer, shorter in (("Maxtek and its affiliates", "Maxtek"), ("Intega, a subsidiary of Air Liquide", "Intega"),
                                ("CEAC International Ltd. (and affiliates)", "CEAC International Ltd.")):
            self.assertTrue(adds_a_description(longer, shorter), longer)
        for longer, shorter in (("ARM Holdings plc", "ARM Holdings"), ("SK hynix", "SK"), ("Amkor Technology", "Amkor"),
                                ("Maxtek", "Maxtek"), ("Maxteks", "Maxtek")):
            self.assertFalse(adds_a_description(longer, shorter), longer)

    def test_spellings_differ_from_the_label_by_more_than_case_or_punctuation(self):
        self.assertEqual(spellings_of("Maxtek", ["MAXTEK", "Maxtek and its affiliates", "Maxtek, Inc.", "Maxtek Inc"]),
                         (["Maxtek and its affiliates", "Maxtek, Inc."], 0))
        self.assertEqual(spellings_of("A", [f"A{n}" for n in range(9)]), ([f"A{n}" for n in range(6)], 3))

    def test_the_page_is_given_the_owners_of_the_companies_it_shows(self):
        self.store.record_leis([("name:tsmc", "T"), ("name:intel", "I"), ("name:nvidia-sub", "S")])
        parents = {lei: {"direct": {"lei": "I", "name": "INTEL CORPORATION"}} for lei in ("T", "S")}
        self.assertEqual(self.build(parents=parents)["owners"], {"name:tsmc": {"name": "INTEL CORPORATION", "id": "name:intel"}})
        self.assertNotIn("owners", self.build())

    def test_the_page_is_given_the_legal_forms_its_names_end_in(self):
        self.assertEqual(legal_forms_in([{"label": "Broadcom Inc."}, {"label": "The Gap", "aliases": ["Infineon Technologies AG"]}]),
                         ["ag", "inc"])


class ColourTest(unittest.TestCase):
    def test_lineage_shows_a_split_on_both_parts_and_a_merger_as_several_sources(self):
        members = {0: ["a", "b", "c"], 1: ["d", "e"], 2: ["f", "g", "h"]}
        found = _lineage(members, {0: 5, 1: 9, 2: 6}, {"a": 5, "b": 5, "d": 5, "f": 6, "g": 7})
        self.assertEqual(found[0], {"from": [[5, 2]], "new": 1, "split_with": [[9, 1]]})
        self.assertEqual(found[1], {"from": [[5, 1]], "new": 1, "split_with": [[5, 2]]})
        self.assertEqual(found[2], {"from": [[6, 1], [7, 1]], "new": 1, "split_with": []})

    def test_a_central_company_keeps_its_colour_while_it_is_in_the_graph(self):
        palette = CentralColours()
        first = palette.assign({0: "a", 1: "b"}, {0: 5, 1: 3}, "abcd")
        # b stops leading but stays in the graph, so it keeps its colour for when it leads again.
        palette.assign({0: "a", 1: "c"}, {0: 5, 1: 3}, "abcd")
        third = palette.assign({0: "b", 1: "a"}, {0: 6, 1: 2}, "abcd")
        self.assertEqual(third, {0: first[1], 1: first[0]})

    def test_a_company_that_leaves_the_graph_loses_its_colour(self):
        palette = CentralColours()
        first = palette.assign({0: "a"}, {0: 5}, "ab")
        palette.assign({0: "b"}, {0: 5}, "b")
        self.assertNotEqual(palette.assign({0: "a"}, {0: 5}, "ab")[0], first[0])

    def test_a_new_colour_avoids_entries_shown_now_or_held_by_a_company_in_the_graph(self):
        palette = CentralColours()
        palette.assign({0: "a", 1: "b"}, {0: 5, 1: 3}, "abc")
        colours = palette.assign({0: "a", 1: "c"}, {0: 5, 1: 3}, "abc")
        self.assertEqual({colour % PALETTE_SIZE for colour in colours.values()}, {0, 2})

    def test_the_larger_community_keeps_a_shared_entry_and_the_other_company_gets_a_new_colour(self):
        palette = CentralColours()
        palette.held, palette.next_colour = {"a": 1, "b": 1 + PALETTE_SIZE}, 2 + PALETTE_SIZE
        colours = palette.assign({0: "a", 1: "b"}, {0: 2, 1: 7}, "ab")
        self.assertEqual(colours[1], 1 + PALETTE_SIZE)
        self.assertNotEqual(colours[0] % PALETTE_SIZE, 1)
        self.assertEqual(palette.held["a"], colours[0])


class PageTest(Built):
    def test_filing_text_cannot_close_the_data_script(self):
        hostile = self.store.relationship("name:evil", "business:nvidia", "supplies_to")
        self.claim(hostile, "nvidia_2014", "</script><script>alert(1)</script><!-- x", "supplier", "Evil")
        html = page(self.build(), "Company links <test>", TEMPLATE)
        self.assertNotIn("alert(1)</script>", html)
        self.assertIn("<title>Company links &lt;test></title>", html)
        data = re.search(r'<script id="graph-data" type="application/json">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn("<", data)
        self.assertIn("</script><script>alert(1)</script><!-- x", quotes(html))

    def test_the_stale_window_comes_from_the_store(self):
        self.assertEqual(self.build()["stale_after_days"], STALE_AFTER.days)
        sources = {path: path.read_text(encoding="utf-8") for path in (FRONTEND / "src").rglob("*") if path.is_file()}
        self.assertTrue(any("stale_after_days" in text for text in sources.values()))
        self.assertEqual([path for path, text in sources.items() if str(STALE_AFTER.days) in text], [])

    def test_every_marker_is_filled(self):
        html = page(self.build(), "t", TEMPLATE)
        for marker in MARKERS:
            self.assertNotIn(marker, html)

    def test_a_marker_missing_or_repeated_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for text in (TEMPLATE.read_text().replace("<!--TITLE-->", ""), TEMPLATE.read_text() + "/*DATA*/"):
                broken = Path(folder) / "page.html"
                broken.write_text(text)
                with self.assertRaises(ValueError):
                    page(self.build(), "t", broken)

    def test_an_unbuilt_viewer_says_how_to_build_it(self):
        with self.assertRaises(FileNotFoundError) as raised:
            page(self.build(), "t", FRONTEND / "dist" / "missing.html")
        self.assertIn("npm install && npm run build", str(raised.exception))

    @unittest.skipUnless(BUILT.exists(), "the viewer is not built; run npm run build in frontend/")
    def test_the_built_viewer_holds_each_marker_once(self):
        html = BUILT.read_text(encoding="utf-8")
        for marker in MARKERS:
            self.assertEqual(html.count(marker), 1, marker)
        self.assertIn('<script id="graph-data" type="application/json">/*DATA*/</script>', html)
        self.assertIn("<title><!--TITLE--></title>", html)


class PackTest(Built):
    def test_unpacking_gives_back_the_payload(self):
        for include_owns in (False, True):
            data = self.build(include_owns=include_owns)
            self.assertEqual(view_pack.unpack(view_pack.pack(data)), data)

    def test_the_same_data_packs_to_the_same_bytes(self):
        self.assertEqual(view_pack.pack(self.build()), view_pack.pack(self.build()))

    def test_ownership_has_chunks_of_its_own(self):
        plain, with_owns = (view_pack.pack(self.build(include_owns=owns))["chunks"] for owns in (False, True))
        self.assertEqual(set(plain), {"claims-0", "unnamed", "snapshot-0", "snapshot-1"})
        self.assertEqual(set(with_owns) - set(plain), {"owns", "owns-claims-0", "owns-snapshot-0", "owns-snapshot-1"})
        self.assertEqual({name: with_owns[name] for name in plain}, plain)

    def test_a_filings_claims_stay_in_one_block(self):
        with mock.patch.object(view_pack, "CLAIMS_PER_BLOCK", 1):
            packed = view_pack.pack(data := self.build())
        self.assertEqual({name for name in packed["chunks"] if name.startswith("claims")}, {"claims-0", "claims-1"})
        self.assertEqual(view_pack.unpack(packed), data)

    def test_a_company_is_listed_by_its_latest_name_with_every_other_name_and_its_most_links(self):
        node = lambda label, *aliases: {"id": "name:a", "label": label, "kind": "counterparty", "aliases": list(aliases)}
        edge = lambda other: {"source": "name:a", "target": other}
        listed = view_pack.companies([{"nodes": [node("Old", "X")], "edges": [edge("name:b"), edge("name:c")]},
                                      {"nodes": [node("New", "Y", "X")], "edges": [edge("name:b")]}])
        self.assertEqual(listed, [{"id": "name:a", "label": "New", "kind": "counterparty", "degree": 2, "aliases": ["X", "Y"]}])


class CommandTest(Built):
    def test_default_cutoffs_run_from_the_year_of_the_first_filing_to_the_year_after_the_last(self):
        self.assertEqual(default_cutoffs(self.store), [cutoff(2014), cutoff(2015), cutoff(2016), cutoff(2017)])
        self.assertEqual(default_cutoffs(Store()), [])

    def test_filings_reads_manifests_that_exist_and_prefers_the_10k(self):
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder) / "m.json"
            manifest.write_text(json.dumps({"slots": {"nvidia_2014": {"company": "NVIDIA CORP", "accession": "acc", "documents": [
                {"type": "EX-21", "url": "https://www.sec.gov/ex21"}, {"type": "10-K", "url": "https://www.sec.gov/10k"}]}}}))
            found = filings([Path(folder) / "missing.json", manifest])
        self.assertEqual(found, {"nvidia_2014": {"company": "NVIDIA CORP", "accession": "acc", "url": "https://www.sec.gov/10k",
                                                 "form": "10-K", "files": [
                                                     {"type": "EX-21", "url": "https://www.sec.gov/ex21", "path": None},
                                                     {"type": "10-K", "url": "https://www.sec.gov/10k", "path": None}]}})

    def test_main_writes_the_page_and_refuses_a_missing_database(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Path(folder) / "graph.sqlite"
            self.store.db.commit()
            on_disk = sqlite3.connect(db)
            self.store.db.backup(on_disk)
            on_disk.close()
            # As in a fresh checkout, SEC's name lists are not saved, so the page is written without registrants.
            with redirect_stdout(io.StringIO()) as printed, redirect_stderr(io.StringIO()) as warned, \
                    mock.patch("linkgraph.store.view.BUILT", TEMPLATE), \
                    mock.patch("linkgraph.annotation.resolve_semis.NAMES", Path(folder) / "sec_names"):
                with self.assertRaises(SystemExit):      # passage links and no semantic check
                    main(["--db", str(db), "--communities", "louvain", "--manifest"])
                self.assertEqual(main(["--db", str(db), "--communities", "louvain", "--no-semantic", "--manifest"]), 0)
            out = Path(folder) / "graph_view.html"
            self.assertTrue(out.exists())
            self.assertIn("2017-01-01: 4 nodes, 3 edges", printed.getvalue())
            self.assertIn("no counterparty is marked as a registrant", warned.getvalue())
            with redirect_stderr(io.StringIO()):
                self.assertEqual(main(["--db", str(Path(folder) / "none.sqlite")]), 1)

    def test_main_finds_the_manifests_itself_and_says_which_filings_none_names(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.store.db.commit()
            with sqlite3.connect(root / "graph.sqlite") as on_disk:
                self.store.db.backup(on_disk)
            url = "https://www.sec.gov/Archives/10k.htm"
            (root / "next_wave_manifest.json").write_text(json.dumps({"slots": {"nvidia_2014": {
                "accession": "acc", "documents": [{"type": "10-K", "url": url}]}}}))
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as warned, \
                    mock.patch("linkgraph.store.view.BUILT", TEMPLATE), mock.patch("linkgraph.store.view.ANNOTATION", root), \
                    mock.patch("linkgraph.annotation.resolve_semis.NAMES", root / "sec_names"):
                self.assertEqual(main(["--db", str(root / "graph.sqlite"), "--communities", "louvain", "--no-semantic"]), 0)
            self.assertEqual(held((root / "graph_view.html").read_text())["documents"]["nvidia_2014"]["url"], url)
            self.assertIn("no manifest names 1 of 2 filings", warned.getvalue())

    def test_selecting_a_viewer_filename_rebuilds_only_that_page(self):
        with tempfile.TemporaryDirectory() as folder:
            graph = Path(folder)
            self.store.record_check_outcomes([CheckOutcome(
                self.early, "semantic", "test", "fail", ("verdict not_stated",), "model", "prompt",
            )])
            with sqlite3.connect(graph / "sample.sqlite") as db:
                self.store.db.commit()
                self.store.db.backup(db)
            unfiltered = graph / "sample_view.html"
            filtered = graph / "sample_semantic_view.html"
            for path in (unfiltered, filtered, graph / "orphan_view.html"):
                path.write_text("previous export", encoding="utf-8")
            with mock.patch("linkgraph.store.view.DEFAULT_DB", graph / "default.sqlite"), \
                    mock.patch("linkgraph.store.view.BUILT", TEMPLATE), \
                    mock.patch("linkgraph.store.view.subprocess.run") as build, \
                    mock.patch("linkgraph.annotation.resolve_semis.NAMES", graph / "sec_names"), \
                    redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(main(["--build-frontend", "--list-pages"]), 0)
                self.assertEqual(printed.getvalue().splitlines(), [filtered.name, unfiltered.name])
                build.assert_not_called()
                options = ["--communities", "louvain", "--company-logos", str(graph / "logos.json"), "--manifest"]
                self.assertEqual(main([unfiltered.name, *options]), 0)
                unfiltered_html = unfiltered.read_text(encoding="utf-8")
                self.assertIn("We buy wafers from TSMC.", quotes(unfiltered_html))
                self.assertEqual(filtered.read_text(encoding="utf-8"), "previous export")
                self.assertEqual(main([filtered.name, "--semantic", "model@prompt", *options]), 0)
                filtered_html = filtered.read_text(encoding="utf-8")
                self.assertIn("Amkor assembles our chips.", quotes(filtered_html))
                self.assertNotIn("We buy wafers from TSMC.", quotes(filtered_html))
                self.assertEqual(unfiltered.read_text(encoding="utf-8"), unfiltered_html)


class LabelTest(Built):
    def test_a_filer_takes_the_short_name_most_filers_use_for_the_name_it_filed_under(self):
        named = {"NVIDIA Corporation": {("amd_2015", 1)}, "Nvidia": {("amd_2016", 2), ("intel_2016", 3)}, "Mellanox": {("intel_2017", 4)} }
        self.assertEqual(_filer_label("NVIDIA CORP", named, list), "Nvidia")
        self.assertEqual(_filer_label("ADVANCED MICRO DEVICES INC", {"AMD": {("intel_2016", 1)}}, list), "AMD")

    def test_a_filer_no_one_names_takes_its_own_spelling(self):
        self.assertEqual(_filer_label("FORMFACTOR INC", {}, lambda: ["FormFactor sells probe cards."]), "FormFactor")
        self.assertEqual(_filer_label("FORMFACTOR INC", {}, list), "Formfactor")

    def test_a_label_leaves_out_the_legal_form_and_what_follows_it(self):
        for written, label in (("Best Buy Co., Inc., or Best Buy", "Best Buy"), ("FLIR SYSTEMS, INC.", "FLIR Systems"),
                               ("Silicon Valley Bank", "Silicon Valley Bank"), ("Johnson & Co", "Johnson & Co"),
                               ("Toshiba Corporation", "Toshiba Corporation")):
            self.assertEqual(without_form(written), label)
        self.assertEqual(without_form("Toshiba Corporation", {("toshiba",)}), "Toshiba")

    def test_a_tie_goes_to_the_spelling_the_node_is_named_after(self):
        self.assertEqual(_most_used({"CAS-FORMER": {("a_2020", 1)}, "XEROX CORP": {("a_2020", 2)}}, "xerox")[0], "XEROX CORP")

    def test_two_nodes_never_share_a_label(self):
        told = _told_apart({"business:new": "SanDisk", "business:old": "Sandisk", "name:a": "Arris", "name:b": "Arris"},
                           {"name:b": "Arris Group, Inc."}, {"business:new": "2025-08-01", "business:old": "2016-02-01"}, {"name:a": 3})
        self.assertEqual(told, {"business:new": "SanDisk", "business:old": "Sandisk (filings to 2016)", "name:a": "Arris",
                                "name:b": "Arris Group, Inc."})
        stopped = _told_apart({"business:old": "SanDisk", "name:new": "Sandisk"}, {}, {"business:old": "2016-02-01"}, {}, "2026-01-01")
        self.assertEqual(stopped, {"business:old": "SanDisk (filings to 2016)", "name:new": "Sandisk"})
        renamed = _told_apart({"name:arris": "Arris", "name:commscope": "Arris"}, {}, {}, {"name:arris": 9}, "", {"name:commscope": "CommScope"})
        self.assertEqual(renamed, {"name:arris": "Arris", "name:commscope": "CommScope"})

    def test_the_page_opens_on_the_filer_with_the_most_supply_links(self):
        self.assertEqual(most_linked_filer(self.build()["snapshots"][-1]), "business:nvidia")


if __name__ == "__main__":
    unittest.main()
