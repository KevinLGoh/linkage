"""The company master prototype on synthetic manifests, surveys and submission histories. Offline."""

import csv
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation import resolve_semis
from linkgraph.store import load as store_load
from linkgraph.store import master as store_master
from linkgraph.store import temporal
from linkgraph.store.master import build, load, submission_histories

GROUPS = {"avago": "broadcom", "broadcom_ltd": "broadcom"}


def business(key):
    return GROUPS.get(key, key)


def entry(anchor, cik, date, identifier, company, role="designer"):
    return {"slot": f"{anchor}_{date[:4]}", "anchor": anchor, "role": role, "identifier": identifier, "cik": cik,
            "company": company, "accession": f"{cik}-{date}", "filing_date": date, "status": "ok"}


def manifest(*entries):
    return {"schema": 1, "slots": {e["slot"]: e for e in entries}}


AVAGO, BROADCOM_LTD, BROADCOM = "0001441634", "0001649338", "0001730168"
CHAIN = manifest(
    entry("avago", AVAGO, "2009-12-18", "1441634", "Avago Technologies LTD", "predecessor"),
    entry("avago", AVAGO, "2015-12-17", "1441634", "Avago Technologies LTD", "predecessor"),
    entry("broadcom_ltd", BROADCOM_LTD, "2016-12-22", "1649338", "Broadcom Pte. Ltd.", "predecessor"),
    entry("broadcom_ltd", BROADCOM_LTD, "2017-12-21", "1649338", "Broadcom Pte. Ltd.", "predecessor"),
    entry("broadcom", BROADCOM, "2018-12-21", "AVGO", "Broadcom Inc."),
    entry("broadcom", BROADCOM, "2025-12-18", "AVGO", "Broadcom Inc."),
    entry("nvidia", "0001045810", "2025-02-26", "NVDA", "NVIDIA CORP"),
)


class BroadcomChainTest(unittest.TestCase):
    def setUp(self):
        self.master = build([CHAIN], business_of=business)

    def test_one_entity_for_three_registrants(self):
        [broadcom] = [e for e in self.master.entities if e.entity_id == "broadcom"]
        self.assertEqual(broadcom.registrant_ciks, (AVAGO, BROADCOM_LTD, BROADCOM))
        self.assertEqual((broadcom.name, broadcom.role), ("Broadcom Inc.", "designer"))

    def test_each_cik_resolves_within_its_registrants_10ks(self):
        for cik, on in ((AVAGO, "2012-06-30"), ("1441634", "2015-12-17"), (BROADCOM_LTD, "2017-06-30"),
                        (BROADCOM, "2020-06-30"), (BROADCOM, "2026-11-27")):
            self.assertEqual(self.master.entity_for_cik(cik, on), "broadcom", (cik, on))

    def test_outside_and_between_the_intervals_nothing_resolves(self):
        self.assertIsNone(self.master.entity_for_cik(AVAGO, "2020-06-30"))
        self.assertIsNone(self.master.entity_for_cik(AVAGO, "2009-06-30"))
        self.assertIsNone(self.master.entity_for_cik(BROADCOM, "2017-06-30"))
        # Avago's last 10-K and Broadcom Limited's first: no registrant's interval covers the gap.
        self.assertIsNone(self.master.entity_for_cik(AVAGO, "2016-06-30"))
        self.assertIsNone(self.master.entity_for_cik(BROADCOM_LTD, "2016-06-30"))

    def test_a_still_filing_registrant_has_no_end(self):
        intervals = {(i.value, i.valid_to) for i in self.master.identifiers if i.scheme == "cik"}
        self.assertIn((BROADCOM, None), intervals)
        self.assertIn(("0001045810", None), intervals)
        self.assertIn((AVAGO, "2015-12-17"), intervals)

    def test_ticker_and_security_placeholder(self):
        tickers = {(i.entity_id, i.value, i.valid_from, i.valid_to) for i in self.master.identifiers if i.scheme == "ticker"}
        self.assertEqual(tickers, {("broadcom", "AVGO", "2018-12-21", None), ("nvidia", "NVDA", "2025-02-26", None)})
        [security] = [s for s in self.master.securities if s.entity_id == "broadcom"]
        self.assertEqual(security.ticker, "AVGO")
        self.assertIn("deferred", security.note)

    def test_without_histories_names_carry_no_dates(self):
        aliases = {a.name: a for a in self.master.aliases if a.entity_id == "broadcom"}
        self.assertEqual(set(aliases), {"Avago Technologies LTD", "Broadcom Pte. Ltd.", "Broadcom Inc."})
        self.assertTrue(all(a.valid_from is None and a.valid_to is None for a in aliases.values()))

    def test_records_are_plain(self):
        records = self.master.records()
        self.assertEqual(set(records), {"entities", "securities", "entity_identifiers", "entity_aliases"})
        json.dumps(records)


class FormerNamesTest(unittest.TestCase):
    SUBMISSION = {"name": "Broadcom Pte. Ltd.", "formerNames": [
        {"name": "Broadcom Ltd", "from": "2016-02-01T00:00:00.000Z", "to": "2018-04-04T00:00:00.000Z"},
        {"name": "Pavonia Ltd", "from": "2015-05-29T00:00:00.000Z", "to": "2016-02-01T00:00:00.000Z"}]}

    def setUp(self):
        self.master = build([CHAIN], submissions={"1649338": self.SUBMISSION}, business_of=business)

    def names_on(self, on):
        return {a.name for a in self.master.aliases_on(on, "broadcom") if a.source.startswith("SEC submissions")}

    def test_former_name_valid_only_within_its_dates(self):
        self.assertEqual(self.names_on("2017-06-30"), {"Broadcom Ltd"})
        self.assertEqual(self.names_on("2015-09-30"), {"Pavonia Ltd"})
        self.assertEqual(self.names_on("2020-01-01"), {"Broadcom Pte. Ltd."})
        self.assertEqual(self.names_on("2014-01-01"), set())

    def test_undated_names_are_returned_on_every_date(self):
        names = {a.name for a in self.master.aliases_on("2017-06-30", "broadcom")}
        self.assertEqual(names, {"Broadcom Ltd", "Avago Technologies LTD", "Broadcom Inc."})


class SurveyTest(unittest.TestCase):
    SURVEY = [
        {"key": "nvidia", "role": "designer", "identifier": "NVDA", "cik": "0001045810", "edgar_name": "NVIDIA CORP",
         "first_year": 2002, "last_year": 2026},
        {"key": "altera", "role": "acquired", "identifier": "768251", "cik": "0000768251", "edgar_name": "ALTERA CORP",
         "first_year": 1996, "last_year": 2015},
        {"key": "broken", "role": "designer", "identifier": "XXXX", "error": "Ticker 'XXXX' not found"},
    ]

    def test_survey_years_bound_what_the_manifests_miss(self):
        master = build([CHAIN], [self.SURVEY], business_of=business)
        cik = {i.value: i for i in master.identifiers if i.scheme == "cik"}
        self.assertEqual((cik["0001045810"].valid_from, cik["0001045810"].valid_to), ("2002-01-01", None))
        self.assertEqual((cik["0000768251"].valid_from, cik["0000768251"].valid_to), ("1996-01-01", "2015-12-31"))
        self.assertEqual(master.entity_for_cik("768251", "2014-03-01"), "altera")
        self.assertIsNone(master.entity_for_cik("768251", "2016-03-01"))
        self.assertNotIn("broken", {e.entity_id for e in master.entities})
        self.assertNotIn("altera", {s.entity_id for s in master.securities if s.ticker})

    def test_a_sampled_manifest_widens_to_the_survey_years(self):
        sampled = manifest(*(e for e in CHAIN["slots"].values() if e["filing_date"] not in ("2009-12-18", "2016-12-22")))
        survey = [{"key": "avago", "cik": AVAGO, "edgar_name": "Avago", "first_year": 2009, "last_year": 2015},
                  {"key": "broadcom_ltd", "cik": BROADCOM_LTD, "edgar_name": "Broadcom", "first_year": 2016, "last_year": 2017},
                  {"key": "broadcom", "cik": BROADCOM, "edgar_name": "Broadcom", "first_year": 2018, "last_year": 2026}]
        master = build([sampled], [survey], business_of=business)
        cik = {i.value: i for i in master.identifiers if i.scheme == "cik"}
        self.assertEqual((cik[AVAGO].valid_from, cik[AVAGO].valid_to), ("2009-01-01", "2015-12-17"))
        self.assertEqual((cik[BROADCOM_LTD].valid_from, cik[BROADCOM_LTD].valid_to), ("2016-01-01", "2017-12-21"))
        self.assertIn("widened", cik[BROADCOM_LTD].source)
        self.assertEqual(master.entity_for_cik(BROADCOM_LTD, "2016-06-30"), "broadcom")
        # With the first 10-K pinned the bound is its filing date again.
        precise = build([CHAIN], [survey], business_of=business)
        self.assertIsNone(precise.entity_for_cik(BROADCOM_LTD, "2016-06-30"))

    def test_duplicate_accessions_across_manifests_count_once(self):
        master = build([CHAIN, CHAIN], business_of=business)
        self.assertEqual(len([i for i in master.identifiers if i.scheme == "cik"]), 4)


class ResolutionTest(unittest.TestCase):
    ROWS = [
        {"mention": "Avago", "cik": "1441634", "registrant": "Avago Technologies LTD", "first_filing": "2014-03-01", "verdict": "right"},
        {"mention": "Apple Inc.", "cik": "320193", "registrant": "Apple Inc.", "first_filing": "2014-03-01", "verdict": "right"},
        {"mention": "Samsung", "cik": "999", "registrant": "Wrong Co", "first_filing": "2014-03-01", "verdict": "wrong"},
        {"mention": "Foxconn", "cik": "", "registrant": "", "first_filing": "2014-03-01", "verdict": "right"},
    ]

    def test_right_verdicts_become_aliases_or_counterparties(self):
        master = build([CHAIN], resolutions=self.ROWS, business_of=business)
        self.assertEqual({e.entity_id for e in master.entities if e.kind == "counterparty"}, {"cik0000320193"})
        self.assertEqual(master.entity_for_cik("320193", "2001-01-01"), "cik0000320193")
        [avago] = [a for a in master.aliases if a.name == "Avago" and a.entity_id == "broadcom"]
        self.assertEqual((avago.seen_on, avago.valid_from), ("2014-03-01", None))
        self.assertIsNone(master.entity_for_cik("999", "2014-03-01"))


class LoadTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)

    def test_absent_inputs(self):
        master = load(self.root, business_of=business)
        self.assertEqual((master.entities, master.aliases), ([], []))

    def test_submission_histories_by_ten_digit_cik(self):
        self.assertEqual(submission_histories(self.root), {})
        (self.root / "sec_names" / "submissions").mkdir(parents=True)
        (self.root / "sec_names" / "submissions" / "CIK0001649338.json").write_text(json.dumps({"sic": "3674"}))
        self.assertEqual(submission_histories(self.root), {BROADCOM_LTD: {"sic": "3674"}})

    def test_reads_every_input_on_disk(self):
        (self.root / "semis_manifest.json").write_text(json.dumps(CHAIN))
        (self.root / "sec_names" / "submissions").mkdir(parents=True)
        (self.root / "sec_names" / "submissions" / "CIK0001649338.json").write_text(json.dumps(FormerNamesTest.SUBMISSION))
        (self.root / "labels").mkdir()
        with (self.root / "labels" / "resolution_dev.csv").open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(ResolutionTest.ROWS[0]))
            writer.writeheader()
            writer.writerows(ResolutionTest.ROWS)
        master = load(self.root, business_of=business)
        self.assertEqual(master.entity_for_cik(BROADCOM_LTD, "2017-01-01"), "broadcom")
        self.assertIn("Broadcom Ltd", {a.name for a in master.aliases_on("2017-01-01", "broadcom")})
        self.assertIn("cik0000320193", {e.entity_id for e in master.entities})


class SharedConstantsTest(unittest.TestCase):
    def test_the_still_filing_window_is_the_stale_window(self):
        self.assertIs(store_master.STILL_FILING_WITHIN, temporal.STALE_AFTER)

    def test_one_state_suffix_pattern_serves_the_store_and_the_resolver(self):
        self.assertIs(store_load.STATE_SUFFIX, store_master.STATE_SUFFIX)
        self.assertIs(resolve_semis.STATE_SUFFIX, store_master.STATE_SUFFIX)
        self.assertEqual(store_master.STATE_SUFFIX.sub("", "LINEAR TECHNOLOGY CORP /CA/"), "LINEAR TECHNOLOGY CORP")
        self.assertEqual(store_master.STATE_SUFFIX.sub("", "TAIWAN SEMICONDUCTOR /ADR/"), "TAIWAN SEMICONDUCTOR /ADR/")


if __name__ == "__main__":
    unittest.main()
