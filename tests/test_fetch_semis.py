"""The all-years selection and slot naming of fetch_semis, and its fetch loop with EDGAR stood in for. Offline."""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from linkgraph.annotation import fetch_corpus, fetch_semis
from linkgraph.annotation.fetch_semis import (ALL_MANIFEST_NAME, ANCHORS, MANIFEST_NAME, PROTOTYPE_ANCHORS,
                                              PROTOTYPE_SURVEY_NAME, Anchor, all_years, assign_slots, select_all_years)
from linkgraph.core.errors import LinkgraphError


def filing(date, accession=None, document="x10k.htm", amendment=False):
    return {"filing_date": date, "accession": accession or f"0000000000-{date[2:4]}-{date[5:7]}{date[8:]}",
            "primary_document": document, "is_amendment": amendment, "form": "10-K", "report_date": date,
            "acceptance_datetime": f"{date}T21:00:00.000Z", "is_inline_xbrl": False}


class SelectionTest(unittest.TestCase):
    def test_original_html_ten_ks_of_the_window_oldest_first(self):
        chosen = select_all_years([filing("2026-02-01"), filing("2024-02-01"), filing("2008-12-30"), filing("2009-01-05"),
                                   filing("2025-12-31"), filing("2015-03-01", document="x10k.txt"),
                                   filing("2016-03-01", amendment=True), filing("2017-03-01", document="X10K.HTML")],
                                  years=(2009, 2025))
        self.assertEqual([f["filing_date"] for f in chosen], ["2009-01-05", "2017-03-01", "2024-02-01", "2025-12-31"])

    def test_the_window_runs_from_the_study_start_to_the_current_year(self):
        self.assertEqual(all_years(date(2026, 1, 2)), (2009, 2026))
        self.assertEqual(all_years(date(2031, 12, 31)), (2009, 2031))
        self.assertEqual(all_years()[1], date.today().year)

    def test_by_default_a_filing_of_the_current_year_is_selected(self):
        this_year = f"{date.today().year}-01-02"
        self.assertEqual([f["filing_date"] for f in select_all_years([filing("2008-12-30"), filing(this_year)])], [this_year])


class LockTest(unittest.TestCase):
    def test_a_second_fetch_on_one_manifest_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with fetch_semis.exclusive(root, "m.json"):
                with self.assertRaises(SystemExit):
                    with fetch_semis.exclusive(root, "m.json"):
                        pass
                with fetch_semis.exclusive(root, "other.json"):
                    pass
            self.assertEqual(list(root.iterdir()), [])


class TransitionReportTest(unittest.TestCase):
    def test_only_the_all_years_mode_asks_for_10kt(self):
        with mock.patch.object(fetch_semis.index, "list_filings", return_value=[]) as listed:
            fetch_semis._ten_ks("0000000001")
            fetch_semis._ten_ks("0000000001", transition=True)
        self.assertEqual([c.kwargs["forms"] for c in listed.call_args_list], [["10-K"], ["10-K", "10-KT"]])

    def test_a_transition_report_takes_the_years_next_slot(self):
        filings = [{"accession": "a", "filing_date": "2016-03-01", "form": "10-K"},
                   {"accession": "t", "filing_date": "2016-11-01", "form": "10-KT"}]
        self.assertEqual(fetch_semis.assign_slots("x", filings, {}), {"a": "x_2016", "t": "x_2016b"})


class SlotTest(unittest.TestCase):
    def test_one_filing_a_year(self):
        filings = [filing("2014-02-18", "a"), filing("2015-02-17", "b")]
        self.assertEqual(assign_slots("amd", filings, {}), {"a": "amd_2014", "b": "amd_2015"})

    def test_two_in_one_year_take_a_letter_in_filing_order(self):
        filings = [filing("2015-01-05", "a"), filing("2015-12-17", "b"), filing("2015-12-30", "c"), filing("2016-12-20", "d")]
        self.assertEqual(assign_slots("avago", filings, {}),
                         {"a": "avago_2015", "b": "avago_2015b", "c": "avago_2015c", "d": "avago_2016"})

    def test_a_pinned_slot_is_kept_even_for_the_later_filing_of_a_year(self):
        # The sampled manifest's "last 10-K" rule can pin the later of two filings under the plain name.
        filings = [filing("2015-01-05", "a"), filing("2015-12-17", "b")]
        self.assertEqual(assign_slots("avago", filings, {"b": "avago_2015"}), {"a": "avago_2015b", "b": "avago_2015"})

    def test_names_stay_when_a_filing_appears_later(self):
        first = assign_slots("x", [filing("2015-12-17", "b")], {})
        again = assign_slots("x", [filing("2015-01-05", "a"), filing("2015-12-17", "b")], first)
        self.assertEqual(again, {"a": "x_2015b", "b": "x_2015"})

    def test_pins_sharing_a_slot_are_refused(self):
        with self.assertRaises(fetch_semis.LinkgraphError):
            assign_slots("x", [], {"a": "x_2015", "b": "x_2015"})


class PrototypeSetTest(unittest.TestCase):
    def test_disjoint_from_the_core_set_and_about_fifty_businesses(self):
        core, prototype = {a.key for a in ANCHORS}, {a.key for a in PROTOTYPE_ANCHORS}
        self.assertFalse(core & prototype)
        self.assertFalse({a.cik for a in ANCHORS} & {a.cik for a in PROTOTYPE_ANCHORS})
        grouped = {"avago", "broadcom_ltd", "marvell_group"}
        self.assertTrue(45 <= len((core - grouped) | prototype) <= 55)
        for anchor in PROTOTYPE_ANCHORS:
            self.assertTrue(anchor.expected_name)

    def test_every_anchor_is_keyed_by_the_cik_the_all_years_manifest_pins(self):
        slots = json.loads((Path(fetch_semis.__file__).parent / ALL_MANIFEST_NAME).read_text(encoding="utf-8"))["slots"]
        pinned = {}
        for entry in slots.values():
            pinned.setdefault(entry["anchor"], set()).add(entry["cik"])
        self.assertEqual({a.key: {a.cik} for a in ANCHORS + PROTOTYPE_ANCHORS}, pinned)
        for anchor in ANCHORS + PROTOTYPE_ANCHORS:
            self.assertRegex(anchor.cik, r"^\d{10}$")

    def test_the_sampled_manifest_refuses_the_prototype_set(self):
        with tempfile.TemporaryDirectory() as root, contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            fetch_semis.main(["--set", "prototype", "--root", root])



def anchor_file(directory, rows, name="cars.json"):
    path = Path(directory) / name
    path.write_text(json.dumps({"anchors": rows}), encoding="utf-8")
    return path


FORD = {"key": "ford", "role": "maker", "cik": "0000037996", "expected_name": "FORD MOTOR"}


class AnchorFileTest(unittest.TestCase):
    def test_a_file_loads_in_order(self):
        with tempfile.TemporaryDirectory() as directory:
            gm = {"key": "general_motors", "role": "maker", "cik": "0001467858", "expected_name": "General Motors",
                  "note": "notes are ignored"}
            self.assertEqual(fetch_semis.load_anchors(anchor_file(directory, [FORD, gm])),
                             (Anchor("ford", "maker", "0000037996", "FORD MOTOR"),
                              Anchor("general_motors", "maker", "0001467858", "General Motors")))

    def test_a_malformed_or_repeated_anchor_is_refused(self):
        bad = {"missing field": [{k: v for k, v in FORD.items() if k != "expected_name"}],
               "short cik": [{**FORD, "cik": "37996"}],
               "bad key": [{**FORD, "key": "Ford Motor"}],
               "repeated key": [FORD, {**FORD, "cik": "0000000001"}],
               "repeated cik": [FORD, {**FORD, "key": "ford_two"}],
               "empty": []}
        with tempfile.TemporaryDirectory() as directory:
            for case, rows in bad.items():
                with self.subTest(case), self.assertRaises(LinkgraphError):
                    fetch_semis.load_anchors(anchor_file(directory, rows))
            (Path(directory) / "broken.json").write_text("[", encoding="utf-8")
            with self.assertRaises(LinkgraphError):
                fetch_semis.load_anchors(Path(directory) / "broken.json")

    def test_a_bundled_set_keeps_its_survey_name_and_another_file_is_named_after_its_stem(self):
        self.assertEqual(fetch_semis.survey_name(fetch_semis.ANCHORS_DIR / "prototype.json"), PROTOTYPE_SURVEY_NAME)
        self.assertEqual(fetch_semis.survey_name(fetch_semis.ANCHORS_DIR / "core.json"), fetch_semis.SURVEY_NAME)
        self.assertEqual(fetch_semis.survey_name(Path("/elsewhere/cars.json")), "cars_survey.json")

    def test_a_key_already_held_under_another_cik_is_refused(self):
        empty = {"slots": {}}
        fetch_semis.check_keys((Anchor("ford", "maker", "0000037996", "FORD"), ANCHORS[0]), empty)
        with self.assertRaises(LinkgraphError):
            fetch_semis.check_keys((Anchor(ANCHORS[0].key, "maker", "0000037996", "FORD"),), empty)
        held = {"slots": {"ford_2020": {"anchor": "ford", "cik": "0000000001"}}}
        with self.assertRaises(LinkgraphError):
            fetch_semis.check_keys((Anchor("ford", "maker", "0000037996", "FORD"),), held)

    def test_the_survey_reads_the_given_file(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(fetch_semis, "survey", return_value=0) as survey:
            path = anchor_file(directory, [FORD])
            self.assertEqual(fetch_semis.main(["--survey", "--anchors", str(path), "--root", directory]), 0)
        self.assertEqual(survey.call_args.args[1:], ((Anchor("ford", "maker", "0000037996", "FORD MOTOR"),), "cars_survey.json"))

    def test_the_sampled_manifest_refuses_an_anchor_file(self):
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit):
            fetch_semis.main(["--anchors", str(anchor_file(directory, [FORD])), "--root", directory])


class SampledModeTest(unittest.TestCase):
    def test_entries_keep_the_year_slots(self):
        filings = [filing("2013-02-01", "a"), filing("2014-02-01", "b"), filing("2019-02-01", "c"), filing("2024-02-01", "d")]
        with mock.patch.object(fetch_semis, "_entity", return_value={"cik": "0000000001", "company_name": "X"}), \
                mock.patch.object(fetch_semis, "_ten_ks", return_value=filings), \
                mock.patch.object(fetch_semis, "_exhibit_21", return_value=[]):
            entries = fetch_semis._entries(Anchor("x", "designer", "0000000001", "X"))
        self.assertEqual([e["slot"] for e in entries], ["x_2014", "x_2019", "x_2024"])
        self.assertEqual(set(entries[0]), {"slot", "anchor", "role", "split", "identifier", "cik", "company", "accession", "form",
                                           "filing_date", "report_date", "acceptance_datetime", "is_inline_xbrl", "documents"})
        self.assertEqual(entries[0]["identifier"], "0000000001")

    def test_the_identifier_is_edgars_ticker_for_the_cik_when_it_lists_one(self):
        entity = {"cik": "0000000001", "company_name": "X CORP", "ticker": "XX"}
        with mock.patch.object(fetch_semis, "_entity", return_value=entity), \
                mock.patch.object(fetch_semis, "_ten_ks", return_value=[filing("2014-02-01", "b")]), \
                mock.patch.object(fetch_semis, "_exhibit_21", return_value=[]):
            entries = fetch_semis._entries(Anchor("x", "designer", "0000000001", "X"))
        self.assertEqual(entries[0]["identifier"], "XX")

    def test_a_name_that_does_not_match_the_cik_fetches_nothing(self):
        with mock.patch.object(fetch_semis, "_entity", return_value={"cik": "0000000001", "company_name": "OTHER"}), \
                self.assertRaises(fetch_semis.LinkgraphError):
            fetch_semis._entries(Anchor("x", "designer", "0000000001", "X CORP"))


class CorpusLinksOptionsTest(unittest.TestCase):
    def test_another_manifest_needs_its_own_links_file(self):
        from linkgraph.annotation import corpus_links
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            corpus_links.main(["--manifest", ALL_MANIFEST_NAME, "--root", "/nonexistent"])


def write_document(root, slot, name, raw):
    path = root / "filings" / "semis" / slot / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    from linkgraph.sources.sec.delivery import content_sha256
    return {"name": name, "type": "10-K", "path": path.relative_to(root).as_posix(), "content_sha256": content_sha256(raw),
            "sha256": "raw", "size": len(raw), "url": f"https://www.sec.gov/Archives/edgar/data/1441634/acc2015b/{name}"}


class AllYearsFetchTest(unittest.TestCase):
    """EDGAR is stood in for: _entity, _ten_ks and the index page. Documents not on disk are 'fetched' from a dict."""

    ANCHOR = Anchor("avago", "predecessor", "0001441634", "Avago")

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        pinned = write_document(self.root, "avago_2015", "avago10k.htm", b"<html>pinned 2015</html>")
        self.sampled = {"schema": 1, "slots": {"avago_2015": {
            **{k: v for k, v in filing("2015-12-17", "acc-2015b").items() if k not in ("primary_document", "is_amendment")},
            "slot": "avago_2015", "anchor": "avago", "role": "predecessor", "split": "semis", "identifier": "1441634",
            "cik": "0001441634", "company": "Avago Technologies LTD", "documents": [pinned], "status": "ok"}}}
        self.sampled_bytes = (json.dumps(self.sampled, indent=1, sort_keys=True) + "\n").encode()
        (self.root / MANIFEST_NAME).write_bytes(self.sampled_bytes)
        self.filings = [filing("2014-12-29", "acc-2014", "avago14.htm"), filing("2015-01-05", "acc-2015a", "avago15a.htm"),
                        filing("2015-12-17", "acc-2015b", "avago10k.htm"), filing("2008-12-20", "acc-2008", "old.htm")]
        self.fetched, self.listed = [], []

    def run_fetch(self, name="Avago Technologies LTD"):
        def fake_fetch(root, entry):
            for document in entry["documents"]:
                path = root / "filings" / entry["split"] / entry["slot"] / document["name"]
                if not path.exists():
                    self.fetched.append(document["name"])
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(document["name"].encode())
                for key, value in dict(size=path.stat().st_size, content_sha256="c", sha256="r", url="u",
                                       path=path.relative_to(root).as_posix()).items():
                    document.setdefault(key, value)

        def fake_index(cik, accession):
            self.listed.append(accession)
            return []

        with mock.patch.object(fetch_semis, "_entity", return_value={"cik": "0001441634", "company_name": name}), \
                mock.patch.object(fetch_semis, "_ten_ks", return_value=self.filings), \
                mock.patch.object(fetch_semis, "_exhibit_21", side_effect=fake_index), \
                mock.patch.object(fetch_semis, "_fetch_documents", side_effect=fake_fetch), \
                contextlib.redirect_stdout(io.StringIO()):
            return fetch_semis.fetch_all_years(self.root, (self.ANCHOR,))

    def test_reuses_the_sampled_pin_and_names_the_rest(self):
        self.assertEqual(self.run_fetch(), 0)
        slots = json.loads((self.root / ALL_MANIFEST_NAME).read_text())["slots"]
        self.assertEqual(sorted(slots), ["avago_2014", "avago_2015", "avago_2015b"])
        self.assertEqual(slots["avago_2015"]["accession"], "acc-2015b")
        self.assertEqual(slots["avago_2015"]["documents"][0]["content_sha256"],
                         self.sampled["slots"]["avago_2015"]["documents"][0]["content_sha256"])
        self.assertEqual(slots["avago_2015b"]["accession"], "acc-2015a")
        self.assertEqual(sorted(self.fetched), ["avago14.htm", "avago15a.htm"])
        self.assertNotIn("acc-2015b", self.listed)
        self.assertEqual((self.root / MANIFEST_NAME).read_bytes(), self.sampled_bytes)

    def test_a_second_run_fetches_nothing(self):
        self.run_fetch()
        self.fetched.clear(), self.listed.clear()
        self.assertEqual(self.run_fetch(), 0)
        self.assertEqual((self.fetched, self.listed), ([], []))

    def test_a_name_mismatch_fetches_nothing(self):
        self.assertEqual(self.run_fetch(name="SOMEONE ELSE INC"), 1)
        self.assertFalse((self.root / ALL_MANIFEST_NAME).exists())
        self.assertEqual(self.fetched, [])

    def run_real_fetch(self):
        """The real _fetch_documents, with only SEC's responses stood in for."""
        requested = []

        def http_get(url, use_cache=True):
            requested.append(url.rsplit("/", 1)[1])
            return url.encode()

        with mock.patch.object(fetch_semis, "_entity", return_value={"cik": "0001441634", "company_name": "Avago"}), \
                mock.patch.object(fetch_semis, "_ten_ks", return_value=self.filings), \
                mock.patch.object(fetch_semis, "_exhibit_21", return_value=[]), \
                mock.patch.object(fetch_corpus.transport, "http_get", side_effect=http_get), \
                contextlib.redirect_stdout(io.StringIO()):
            status = fetch_semis.fetch_all_years(self.root, (self.ANCHOR,))
        return status, requested, json.loads((self.root / ALL_MANIFEST_NAME).read_text())["slots"]

    def test_pinned_bytes_are_read_from_disk_not_requested(self):
        status, requested, slots = self.run_real_fetch()
        self.assertEqual(status, 0)
        self.assertEqual(sorted(requested), ["avago14.htm", "avago15a.htm"])
        self.assertEqual(slots["avago_2015"]["documents"], self.sampled["slots"]["avago_2015"]["documents"])

    def test_a_changed_pinned_file_fails_and_is_not_repinned(self):
        (self.root / "filings" / "semis" / "avago_2015" / "avago10k.htm").write_bytes(b"<html>changed</html>")
        status, requested, slots = self.run_real_fetch()
        self.assertEqual(status, 1)
        self.assertNotIn("avago10k.htm", requested)
        self.assertEqual(slots["avago_2015"]["status"], "failed")
        self.assertEqual(slots["avago_2015"]["documents"], self.sampled["slots"]["avago_2015"]["documents"])

    def test_verify_reads_the_named_manifest(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(fetch_semis.verify(self.root), 0)
            self.assertEqual(fetch_semis.verify(self.root, ALL_MANIFEST_NAME), 1)


if __name__ == "__main__":
    unittest.main()
