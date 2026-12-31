"""Loading extracted links into the point-in-time store, and the Gephi export, on small synthetic link lists."""

import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

from linkgraph.store import Store
from linkgraph.store.export import GEXF_NS, communities, edges, export, industries, parse_cutoff
from linkgraph.store.load import IssuerName, Resolver, load, name_on
from linkgraph.store.load import main as load_main
from linkgraph.store.master import build as build_master

INGESTED = datetime(2026, 11, 27, tzinfo=timezone.utc)
ISSUERS = {"nvidia": "NVIDIA CORP", "amkor": "AMKOR TECHNOLOGY, INC.", "qualcomm": "QUALCOMM INC/DE", "amd": "ADVANCED MICRO DEVICES INC",
           "xilinx": "XILINX INC", "avago": "Avago Technologies LTD", "broadcom": "Broadcom Inc.", "broadcom_corp": "BROADCOM CORP",
           "idt": "Renesas Electronics America Inc.", "diodes": "DIODES INC /DEL/"}
CIKS = {anchor: f"{number:010d}" for number, anchor in enumerate(ISSUERS, start=1)}
# The years each fixture issuer files a 10-K, so the resolver knows its names and dates: Avago gives way to Broadcom Inc.,
# Broadcom Corp. stops filing, and IDT stops before EDGAR renames it after Renesas.
FILES_IN = {"avago": ("2014",), "broadcom": ("2019", "2024"), "broadcom_corp": ("2014",), "idt": ("2014", "2017")}


def link(slot: str, counterparty: str, role: str = "customer", status: str = "current", **extra) -> dict:
    anchor = slot.rsplit("_", 1)[0]
    year = slot.rsplit("_", 1)[1]
    return {"slot": slot, "anchor": anchor, "business": anchor, "issuer": ISSUERS[anchor], "issuer_cik": CIKS[anchor],
            "filing_date": f"{year}-02-20",
            "available_at": f"{year}-02-20T21:30:00+00:00", "counterparty": counterparty, "role": role, "status": status,
            "exposure": extra.pop("exposure", ""), "quote": f"{counterparty} quote", "narrative_id": "n1",
            "source": "ex21" if role == "subsidiary" else "text", "source_check": True, **extra}


class Loaded(unittest.TestCase):
    def build(self, *links: dict, submissions: dict | None = None) -> None:
        slots: dict[str, dict] = {}
        for item in links:
            slots.setdefault(item["slot"], {"links": []})["links"].append(item)
        for anchor in ISSUERS:
            for year in FILES_IN.get(anchor, ("2014", "2024")):
                slots.setdefault(f"{anchor}_{year}", {"links": [link(f"{anchor}_{year}", f"{anchor} sub one", "subsidiary")]})
        acceptance = {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots}
        self.store = Store()
        self.counts = load(self.store, slots, acceptance, INGESTED, submissions)

    def relationships(self, type: str = "supplies_to") -> set[tuple[str, str]]:
        return {(r["source"], r["target"]) for r in
                self.store.db.execute("SELECT source, target FROM relationships WHERE type = ?", (type,))}

    def kinds(self) -> list[str]:
        return [row[0] for row in self.store.db.execute("SELECT kind FROM assertions WHERE role != 'subsidiary' ORDER BY id")]


class DirectionTest(Loaded):
    def test_each_role_has_its_direction(self):
        self.build(link("nvidia_2019", "Dell Inc.", "customer"), link("nvidia_2019", "Foundry Co", "supplier"),
                   link("nvidia_2019", "Mellanox Technologies Ltd", "subsidiary"))
        self.assertEqual(self.relationships(), {("business:nvidia", "name:dell"), ("name:foundry", "business:nvidia")})
        self.assertIn(("business:nvidia", "name:mellanox-technologies-ltd"), self.relationships("owns"))

    def test_a_counterparty_named_like_a_corpus_issuer_is_that_business(self):
        self.build(link("amkor_2019", "Qualcomm Technologies, Inc.", "customer"),
                   link("nvidia_2019", "Amkor Technology", "supplier"))
        self.assertEqual(self.relationships(), {("business:amkor", "business:qualcomm"), ("business:amkor", "business:nvidia")})

    def test_a_subsidiary_named_after_its_parent_is_not_the_parent(self):
        self.build(link("nvidia_2019", "NVIDIA GmbH", "subsidiary"), link("nvidia_2019", "NVIDIA Ltd", "subsidiary"))
        owned = {target for source, target in self.relationships("owns") if source == "business:nvidia"}
        self.assertTrue({"name:nvidia-gmbh", "name:nvidia-ltd"} <= owned)

    def test_a_subsidiary_with_another_issuers_full_name_is_that_business(self):
        self.build(link("amd_2024", "Xilinx, Inc", "subsidiary"), link("amd_2024", "Xilinx GmbH", "subsidiary"))
        owned = {target for source, target in self.relationships("owns") if source == "business:amd"}
        self.assertTrue({"business:xilinx", "name:xilinx-gmbh"} <= owned)

    def test_a_name_two_businesses_held_means_the_one_holding_it_on_the_filing_date(self):
        self.build(link("amkor_2014", "Broadcom Corporation"), link("nvidia_2020", "Broadcom"),
                   link("qualcomm_2014", "Avago Technologies"))
        self.assertEqual(self.relationships(), {("business:amkor", "business:broadcom_corp"),
                                                ("business:nvidia", "business:broadcom"), ("business:qualcomm", "business:broadcom")})
        self.assertEqual(self.counts["ambiguous names"], 0)

    def test_a_name_nobody_holds_on_the_filing_date_stays_a_name_node(self):
        # Broadcom Corp.'s last 10-K is 2014 and Broadcom Inc.'s first is 2019, so in 2017 "Broadcom" is left unresolved.
        self.build(link("amkor_2017", "Broadcom"), link("amkor_2018", "Xilinx"))
        self.assertEqual(self.relationships(), {("business:amkor", "name:broadcom"), ("business:amkor", "business:xilinx")})

    def test_a_name_two_businesses_hold_on_one_date_stays_a_name_node(self):
        # A 2015 10-K starts Broadcom Inc.'s dates while Broadcom Corp.'s 2014 one still holds.
        self.build(link("amkor_2015", "Broadcom"), link("broadcom_2015", "Broadcom sub", "subsidiary"))
        self.assertEqual(self.relationships(), {("business:amkor", "name:broadcom")})
        self.assertEqual(self.counts["ambiguous names"], 1)

    def test_a_current_name_taken_after_the_last_10k_never_counts(self):
        idt = {"name": "Renesas Electronics America Inc.",
               "formerNames": [{"name": "INTEGRATED DEVICE TECHNOLOGY INC", "from": "1994-01-01T00:00:00.000Z",
                                "to": "2019-04-01T00:00:00.000Z"}]}
        self.build(link("amkor_2015", "Renesas Electronics Corporation"), link("nvidia_2016", "Integrated Device Technology, Inc."),
                   submissions={CIKS["idt"]: idt})
        self.assertEqual(self.relationships(), {("business:amkor", "name:renesas-electronics"),
                                                ("business:nvidia", "business:idt")})

    def test_a_filer_is_recorded_under_the_name_it_held_when_it_filed(self):
        cree = {"name": "WOLFSPEED, INC.", "formerNames": [{"name": "CREE INC", "from": "1994-01-01T00:00:00.000Z",
                                                             "to": "2021-10-01T00:00:00.000Z"}]}
        self.assertEqual([name_on("WOLFSPEED, INC.", cree, day) for day in ("2015-08-01", "2024-08-01")],
                         ["CREE INC", "WOLFSPEED, INC."])
        self.assertEqual(name_on("ACME INC", None, "2015-08-01"), "ACME INC")

    def test_a_name_whose_filer_stopped_still_means_it_unless_another_took_the_name(self):
        ended = [IssuerName("xilinx", "XILINX INC", "2009-05-01", "2022-08-01")]
        for taken, node in (({}, "business:xilinx"), ({("xilinx",): "2023-06-01"}, "name:xilinx")):
            self.assertEqual(Resolver(ended, taken=taken).node("Xilinx, Inc.", "competitor", "amd", "2024-01-31"), node)

    def test_without_a_saved_history_the_current_name_holds_throughout(self):
        self.build(link("amkor_2015", "Renesas Electronics Corporation"))
        self.assertEqual(self.relationships(), {("business:amkor", "business:idt")})

    def test_a_foreign_form_never_names_a_business_that_only_ever_had_us_forms(self):
        # Broadcom Corp.'s 2014 10-K still holds in early 2015, but "Broadcom Ltd" is another legal entity.
        self.build(link("amkor_2015", "Broadcom Ltd"), link("nvidia_2015", "Broadcom Corporation"))
        self.assertEqual(self.relationships(), {("business:amkor", "name:broadcom"), ("business:nvidia", "business:broadcom_corp")})
        self.assertEqual(self.counts["names of another legal form"], 1)

    def test_a_us_form_written_loosely_still_matches(self):
        self.build(link("amkor_2019", "Qualcomm Corporation"), link("amkor_2019", "Advanced Micro Devices Corp."))
        self.assertEqual(self.relationships(), {("business:amkor", "business:qualcomm"), ("business:amkor", "business:amd")})

    def test_a_form_of_any_name_the_business_ever_had_matches(self):
        # Broadcom Inc. is a US form, but the business also filed as Avago Technologies LTD.
        self.build(link("amkor_2020", "Broadcom Limited"))
        self.assertEqual(self.relationships(), {("business:amkor", "business:broadcom")})

    def test_a_three_letter_state_suffix_is_dropped(self):
        self.build(link("amkor_2019", "Diodes Incorporated"))
        self.assertEqual(self.relationships(), {("business:amkor", "business:diodes")})

    def test_an_adr_facility_is_not_the_foreign_issuer(self):
        resolver = Resolver([IssuerName("murata", "MURATA MANUFACTURING CO., LTD./ADR")])
        self.assertEqual(resolver.node("Murata Manufacturing", "customer", "amkor", "2019-01-01"),
                         "name:murata-manufacturing")

    def test_one_filing_repeating_a_link_adds_evidence_not_edges(self):
        self.build(link("nvidia_2019", "Dell Inc.", exposure="12% revenue"), link("nvidia_2019", "Dell", exposure="named"),
                   link("nvidia_2024", "Dell"))
        self.assertEqual(self.relationships(), {("business:nvidia", "name:dell")})
        self.assertEqual(self.kinds(), ["asserts"] * 3)


class StatusTest(Loaded):
    def test_statuses_map_to_assertion_kinds(self):
        self.build(*(link("nvidia_2019", f"Firm {status}", status=status)
                     for status in ("current", "past", "unclear", "terminated", "negated", "proposed")))
        self.assertEqual(sorted(self.kinds()), ["asserts", "asserts", "asserts", "negates", "proposes", "terminates"])
        self.assertEqual(self.counts["assertions proposes"], 1)

    def test_a_proposed_link_is_stored_but_not_exported_until_asserted(self):
        self.build(link("nvidia_2019", "Dell", status="proposed"), link("nvidia_2024", "Dell"))
        (relationship,) = self.store.db.execute("SELECT id FROM relationships WHERE target = 'name:dell'").fetchone()
        self.assertEqual(self.store.state(relationship, parse_cutoff("2020-01-01")).status, "proposed")
        self.assertEqual(edges(self.store, parse_cutoff("2020-01-01")), [])
        self.assertEqual([(e.target, e.status, e.evidence_count) for e in edges(self.store, parse_cutoff("2025-01-01"))],
                         [("name:dell", "active", 1)])

    def test_a_past_link_is_historical_evidence_not_a_current_confirmation(self):
        self.build(link("nvidia_2024", "Dell", status="past", exposure="30% revenue"))
        (relationship,) = self.store.db.execute("SELECT id FROM relationships WHERE target = 'name:dell'").fetchone()
        state = self.store.state(relationship, parse_cutoff("2025-01-01"))
        self.assertEqual((state.status, state.last_confirmed_at, state.evidence_count, state.exposures),
                         ("stale", None, 1, ()))

    def test_a_past_link_neither_refreshes_nor_reactivates(self):
        self.build(link("nvidia_2014", "Dell"), link("nvidia_2019", "Dell", status="terminated"),
                   link("nvidia_2024", "Dell", status="past"), link("nvidia_2019", "HP", exposure="12% revenue"),
                   link("nvidia_2024", "HP", status="past", exposure="30% revenue"))
        states = {e.target: e for e in edges(self.store, parse_cutoff("2025-01-01"))}
        self.assertEqual((states["name:dell"].status, states["name:dell"].evidence_count), ("ended", 2))
        self.assertEqual((states["name:hp"].status, states["name:hp"].last_confirmed_at,
                          states["name:hp"].evidence_count, states["name:hp"].exposure),
                         ("stale", "2019-02-20T21:00:00+00:00", 2, "12% revenue"))

    def test_a_past_link_does_not_conflict_with_a_present_negation(self):
        self.build(link("nvidia_2019", "Dell", status="negated"), link("nvidia_2024", "Dell", status="past"))
        (relationship,) = self.store.db.execute("SELECT id FROM relationships WHERE target = 'name:dell'").fetchone()
        state = self.store.state(relationship, parse_cutoff("2025-01-01"))
        self.assertEqual((state.status, state.last_confirmed_at, state.evidence_count), ("unknown", None, 1))

    def test_position_in_the_filing_decides_within_one_filing(self):
        self.build(link("nvidia_2019", "Dell"), link("nvidia_2019", "Dell", status="terminated"),
                   link("nvidia_2019", "HP", status="terminated"), link("nvidia_2019", "HP"))
        cutoff = parse_cutoff("2019-03-01")
        self.assertEqual(sorted((e.target, e.status) for e in edges(self.store, cutoff)),
                         [("name:dell", "ended"), ("name:hp", "active")])

    def test_ordinal_is_the_position_in_the_filing_counting_skipped_links(self):
        self.build(link("nvidia_2019", "Inc."), link("nvidia_2019", "Dell"), link("nvidia_2019", "HP", status="terminated"))
        rows = self.store.db.execute("SELECT raw_counterparty, ordinal FROM assertions WHERE document_id = 'nvidia_2019'")
        self.assertEqual(sorted(tuple(row) for row in rows), [("Dell", 1), ("HP", 2)])

    def test_provenance_is_kept_on_the_assertion(self):
        self.build(link("nvidia_2019", "Dell Inc.", status="unclear", narrative_id="n7"),
                   link("nvidia_2019", "NVIDIA GmbH", "subsidiary", jurisdiction="Germany", narrative_id=""))
        rows = {row["raw_counterparty"]: row for row in self.store.db.execute(
            "SELECT * FROM assertions WHERE document_id = 'nvidia_2019'")}
        dell, gmbh = rows["Dell Inc."], rows["NVIDIA GmbH"]
        self.assertEqual((dell["kind"], dell["source_status"], dell["method"], dell["role"], dell["raw_issuer"],
                          dell["narrative_id"], dell["source_check"], dell["confidence"]),
                         ("asserts", "unclear", "text", "customer", "NVIDIA CORP", "n7", 1, None))
        self.assertEqual((gmbh["method"], gmbh["jurisdiction"], gmbh["narrative_id"]), ("ex21", "Germany", None))

    def test_unnamed_and_self_links_are_skipped_and_counted(self):
        self.build(link("nvidia_2019", "Inc."), link("nvidia_2019", "(12)", "subsidiary"), link("nvidia_2019", "Nvidia Corp"))
        self.assertEqual((self.counts["skipped unnamed"], self.counts["skipped self-link"]), (2, 1))


class PointInTimeTest(Loaded):
    def setUp(self):
        self.build(link("nvidia_2019", "Dell"), link("nvidia_2024", "HP"), link("nvidia_2024", "Dell", status="terminated"))

    def test_documents_are_reconstructed_filings(self):
        row = self.store.db.execute("SELECT * FROM documents WHERE id = 'nvidia_2019'").fetchone()
        self.assertEqual((row["published_at"], row["available_at"], row["availability_observed"]),
                         ("2019-02-20T21:00:00+00:00", "2019-02-20T21:30:00+00:00", 0))

    def test_a_snapshot_sees_only_filings_available_by_the_cutoff(self):
        def view(cutoff: str) -> set[tuple[str, str]]:
            return {(e.target, e.status) for e in edges(self.store, parse_cutoff(cutoff))}
        self.assertEqual(view("2019-02-20T21:15:00+00:00"), set())
        self.assertEqual(view("2020-01-01"), {("name:dell", "active")})
        self.assertEqual(view("2025-01-01"), {("name:dell", "ended"), ("name:hp", "active")})

    def test_loaded_rows_are_written_once(self):
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            self.store.db.execute("UPDATE assertions SET raw_counterparty = 'Dell Technologies'")
        with self.assertRaisesRegex(sqlite3.DatabaseError, "written once"):
            self.store.db.execute("DELETE FROM assertions")


class ExportTest(Loaded):
    def setUp(self):
        self.build(link("nvidia_2019", "Dell", exposure="12% revenue"), link("nvidia_2019", "Mellanox", "subsidiary"),
                   link("amkor_2019", "Qualcomm Incorporated"), link("amkor_2019", "Apple"))

    def write(self, include_owns: bool, industry: dict | None = None) -> ET.Element:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "graph.gexf"
            export(self.store, parse_cutoff("2020-01-01"), out, include_owns, industry=industry)
            return ET.parse(out).getroot()

    def test_sector_is_the_registrants_sic_description_and_unknown_without_one(self):
        root = self.write(False, {"business:nvidia": ("3674", "Semiconductors & Related Devices")})
        ns = {"g": GEXF_NS}
        attributes = {n.get("id"): {v.get("for"): v.get("value") for v in n.iterfind("g:attvalues/g:attvalue", ns)}
                      for n in root.iterfind(".//g:node", ns)}
        self.assertEqual((attributes["business:nvidia"]["sector"], attributes["business:nvidia"]["sic"]),
                         ("Semiconductors & Related Devices", "3674"))
        self.assertEqual(attributes["business:amkor"]["sector"], "unknown")
        self.assertNotIn("sic", attributes["business:amkor"])
        self.assertEqual(attributes["name:dell"]["sector"], "unknown")

    def test_gexf_parses_and_leaves_out_owns_by_default(self):
        root = self.write(include_owns=False)
        ns = {"g": GEXF_NS}
        self.assertEqual(root.get("version"), "1.3")
        relations = {e.find("g:attvalues/g:attvalue[@for='relation']", ns).get("value")
                     for e in root.iterfind(".//g:edge", ns)}
        self.assertEqual(relations, {"supplies_to"})
        nodes = {n.get("id"): n for n in root.iterfind(".//g:node", ns)}
        self.assertEqual(nodes["business:qualcomm"].get("label"), "Qualcomm")
        kind = {i: n.find("g:attvalues/g:attvalue[@for='kind']", ns).get("value") for i, n in nodes.items()}
        self.assertEqual(kind["business:amkor"], "issuer")
        self.assertEqual(kind["name:dell"], "counterparty")
        dell = root.find(".//g:edge[@target='name:dell']", ns)
        self.assertEqual(dell.find("g:attvalues/g:attvalue[@for='exposure']", ns).get("value"), "12% revenue")

    def test_communities_ignore_owns_edges_and_nodes_without_supply_links_have_none(self):
        ns = {"g": GEXF_NS}

        def community(root: ET.Element) -> dict[str, str | None]:
            return {n.get("id"): next((v.get("value") for v in n.iterfind("g:attvalues/g:attvalue", ns) if v.get("for") == "community"), None)
                    for n in root.iterfind(".//g:node", ns)}

        plain, with_owns = community(self.write(False)), community(self.write(True))
        self.assertEqual({k: v for k, v in with_owns.items() if k in plain}, plain)
        self.assertIsNone(with_owns["name:mellanox"])

    def test_owns_edges_on_request(self):
        root = self.write(include_owns=True)
        relations = [e.get("label") for e in root.iterfind(f".//{{{GEXF_NS}}}edge")]
        self.assertIn("owns", relations)

    def test_communities_are_deterministic_and_ranked_by_size(self):
        links = edges(self.store, parse_cutoff("2020-01-01"))
        first, method = communities(links)
        self.assertEqual(first, communities(list(reversed(links)))[0])
        self.assertTrue(method.startswith(("Leiden", "Louvain")))
        self.assertEqual(first["business:amkor"], first["name:apple"])
        self.assertNotEqual(first["business:amkor"], first["business:nvidia"])
        self.assertEqual(first["business:amkor"], 0)



class IndustryTest(unittest.TestCase):
    """Avago gives way to Broadcom Ltd. in December 2016 and to Broadcom Inc. in December 2018."""

    AVAGO, BROADCOM_LTD, BROADCOM = "0001441634", "0001649338", "0001730168"

    def setUp(self):
        def entry(anchor: str, cik: str, filed: str) -> dict:
            return {"anchor": anchor, "cik": cik, "company": anchor, "accession": f"{cik}-{filed}", "filing_date": filed}

        filings = [entry("avago", self.AVAGO, "2009-12-18"), entry("avago", self.AVAGO, "2015-12-17"),
                   entry("broadcom_ltd", self.BROADCOM_LTD, "2016-12-22"), entry("broadcom_ltd", self.BROADCOM_LTD, "2017-12-21"),
                   entry("broadcom", self.BROADCOM, "2018-12-21"), entry("broadcom", self.BROADCOM, "2025-12-18"),
                   entry("amkor", "0001047127", "2025-02-20")]
        self.master = build_master([{"slots": {str(i): e for i, e in enumerate(filings)}}],
                                   business_of=lambda key: "broadcom" if key in ("avago", "broadcom_ltd") else key)
        self.histories = {self.AVAGO: {"sic": "3674", "sicDescription": "Semiconductors & Related Devices"},
                          self.BROADCOM_LTD: {"sic": "3670", "sicDescription": "Electronic Components & Accessories"},
                          self.BROADCOM: {"sic": "3674", "sicDescription": "Semiconductors & Related Devices"}}

    def test_the_registrant_holding_at_the_cutoff_gives_the_code(self):
        found = industries(self.master, self.histories, parse_cutoff("2017-06-01"))
        self.assertEqual(found["business:broadcom"], ("3670", "Electronic Components & Accessories"))

    def test_a_registrant_without_a_saved_sic_passes_to_the_latest_before_it(self):
        found = industries(self.master, {**self.histories, self.BROADCOM_LTD: {"name": "Broadcom Ltd"}},
                           parse_cutoff("2017-06-01"))
        self.assertEqual(found["business:broadcom"][0], "3674")

    def test_before_any_registrant_starts_the_first_gives_the_code(self):
        found = industries(self.master, self.histories, parse_cutoff("2005-01-01"))
        self.assertEqual(found["business:broadcom"], ("3674", "Semiconductors & Related Devices"))

    def test_a_business_without_a_saved_history_is_absent(self):
        self.assertNotIn("business:amkor", industries(self.master, self.histories, parse_cutoff("2025-06-01")))


class ProseRoleTest(Loaded):
    def test_rivals_and_partners_run_from_the_issuer(self):
        self.build(link("amd_2019", "NVIDIA Corporation", "competitor"), link("amd_2019", "Higon Information Technology Co", "partner"))
        self.assertEqual(self.relationships("competes_with"), {("business:amd", "business:nvidia")})
        self.assertEqual(self.relationships("partners_with"), {("business:amd", "name:higon-information-technology")})
        self.assertEqual(self.relationships(), set())

    def test_each_side_naming_the_other_gives_one_relationship_per_side(self):
        self.build(link("amd_2019", "Nvidia", "competitor"), link("nvidia_2019", "Advanced Micro Devices", "competitor"),
                   link("nvidia_2024", "AMD", "competitor"))
        self.assertEqual(self.relationships("competes_with"),
                         {("business:amd", "business:nvidia"), ("business:nvidia", "business:amd"), ("business:nvidia", "name:amd")})

    def test_a_proposed_partner_is_stored_but_not_exported(self):
        self.build(link("xilinx_2019", "Advanced Micro Devices", "partner", status="proposed"))
        self.assertEqual(self.relationships("partners_with"), {("business:xilinx", "business:amd")})
        self.assertEqual(self.counts["assertions proposes"], 1)
        self.assertEqual([e for e in edges(self.store, parse_cutoff("2020-01-01")) if e.type == "partners_with"], [])

    def test_rivals_and_partners_are_exported_only_on_request(self):
        self.build(link("amd_2019", "NVIDIA Corporation", "competitor"), link("amd_2019", "Microsoft", "customer"))
        cutoff = parse_cutoff("2020-01-01")
        self.assertEqual({e.type for e in edges(self.store, cutoff)}, {"supplies_to"})
        self.assertEqual({e.type for e in edges(self.store, cutoff, include_prose=True)}, {"supplies_to", "competes_with"})


class ExtractionIdentityTest(unittest.TestCase):
    """What extracted each document's links: from the link file when it says, else what the loader can say, never mixed."""

    def load(self, slots: dict, links_sha256: str | None = "f" * 64) -> Store:
        store = Store()
        self.counts = load(store, slots, {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots}, INGESTED,
                           links_sha256=links_sha256)
        return store

    def identities(self, store: Store) -> dict[str, tuple]:
        return {row[0]: tuple(row[1:]) for row in store.db.execute(
            "SELECT document_id, extractor, rules_sha256, code_tag, recorded, links_sha256 FROM document_extractions")}

    def test_a_file_from_before_the_field_is_recorded_at_load_as_the_rules_extractors(self):
        store = self.load({"nvidia_2019": {"links": [link("nvidia_2019", "Dell")]}, "nvidia_2024": {"links": []}})
        expected = ("rules", None, None, "load", "f" * 64)
        self.assertEqual(self.identities(store), {"nvidia_2019": expected, "nvidia_2024": expected})
        self.assertEqual(self.counts["extraction recorded at load"], 2)

    def test_the_link_files_own_record_is_kept_and_never_filled_in_at_load(self):
        recorded = {"extractor": "rules", "rules_sha256": "0" * 64}
        store = self.load({"nvidia_2019": {"links": [link("nvidia_2019", "Dell")], "extraction": recorded},
                           "nvidia_2024": {"links": []}}, links_sha256=None)
        self.assertEqual(self.identities(store), {"nvidia_2019": ("rules", "0" * 64, None, "extraction", None),
                                                  "nvidia_2024": ("rules", None, None, "load", None)})

    def test_an_llm_link_keeps_the_model_and_prompt_it_carries_and_nothing_is_guessed(self):
        store = self.load({"nvidia_2019": {"links": [
            link("nvidia_2019", "Dell", source="llm", model="some-model", prompt_version="relations_v1"),
            link("nvidia_2019", "HP", source="llm"), link("nvidia_2019", "Apple")]}})
        self.assertEqual(self.identities(store), {"nvidia_2019": (None, None, None, "load", "f" * 64)})
        found = store.extraction_identity()
        self.assertEqual((found["llm_assertions"], found["llm_assertions_without_model"], found["models"]),
                         (2, 1, [{"model": "some-model", "prompt_version": "relations_v1", "assertions": 1}]))

    def test_main_records_the_hash_of_the_bytes_it_loaded(self):
        slots = {"nvidia_2019": {"links": [link("nvidia_2019", "Dell")]}}
        with tempfile.TemporaryDirectory() as folder:
            links, manifest, db = Path(folder) / "links.json", Path(folder) / "manifest.json", Path(folder) / "g.sqlite"
            links.write_text(json.dumps(slots, indent=1))
            manifest.write_text(json.dumps({"slots": {"nvidia_2019": {"acceptance_datetime": "2019-02-20T21:00:00.000Z"}}}))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(load_main(["--db", str(db), "--links", str(links), "--manifest", str(manifest),
                                            "--ingested-at", "2026-11-28T00:00:00+00:00"]), 0)
            store = Store(str(db))
            self.assertEqual(self.identities(store)["nvidia_2019"][4], hashlib.sha256(links.read_bytes()).hexdigest())
            store.db.close()


if __name__ == "__main__":
    unittest.main()
