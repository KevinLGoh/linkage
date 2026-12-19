"""A corpus of its own for another industry: its file names, its fetch, and the readers that find its manifest. Offline."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import check_relations, compare_arms, corpora, fetch_semis, relations_sheet, resolve_semis, successions
from linkgraph.annotation.fetch_semis import ALL_MANIFEST_NAME, Anchor
from linkgraph.core.errors import LinkgraphError
from linkgraph.store import load as store_load
from linkgraph.store import master

FORD = {"key": "ford", "role": "maker", "cik": "0000037996", "expected_name": "FORD MOTOR"}
ENTRY = {"slot": "ford_2020", "anchor": "ford", "role": "maker", "cik": "0000037996", "identifier": "F",
         "company": "FORD MOTOR CO", "accession": "acc-1", "filing_date": "2020-02-05",
         "acceptance_datetime": "2020-02-05T21:00:00.000Z", "status": "ok"}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


class NamesTest(unittest.TestCase):
    def test_a_corpus_keeps_every_file_under_its_own_name(self):
        cars = corpora.corpus("cars")
        self.assertEqual((cars.survey, cars.manifest, cars.links), ("corpus_cars_survey.json", "corpus_cars_manifest.json",
                                                                    "corpus_cars_links.json"))
        self.assertEqual((cars.db, cars.gexf("2020-01-01")), (Path("graph/corpus_cars.sqlite"),
                                                              Path("graph/corpus_cars_2020-01-01_semantic.gexf")))

    def test_a_name_that_is_not_a_key_or_names_the_semiconductor_corpus_is_refused(self):
        for name in ("Cars", "cars-2", "_cars", "", "semis"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                corpora.corpus(name)

    def test_the_manifests_and_surveys_found_are_the_corpus_ones_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("corpus_cars_manifest.json", "corpus_steel_manifest.json", "corpus_steel_survey.json",
                         ALL_MANIFEST_NAME, "corpus_Bad_manifest.json"):
                write_json(root / name, {"slots": {}})
            self.assertEqual(corpora.manifest_names(root), ("corpus_cars_manifest.json", "corpus_steel_manifest.json"))
            self.assertEqual(corpora.survey_names(root), ("corpus_steel_survey.json",))

    def test_every_saved_manifest_is_found_whatever_fetched_it(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("next_wave_manifest.json", "corpus_cars_manifest.json", ALL_MANIFEST_NAME, "corpus_cars_links.json"):
                write_json(root / name, {"slots": {}})
            self.assertEqual([path.name for path in corpora.saved_manifests(root)],
                             ["corpus_cars_manifest.json", "next_wave_manifest.json", ALL_MANIFEST_NAME])


class FetchTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.anchors = write_json(self.root / "cars.json", {"anchors": [FORD]})

    def test_the_survey_and_the_fetch_write_the_corpus_files(self):
        anchor = (Anchor("ford", "maker", "0000037996", "FORD MOTOR"),)
        with mock.patch.object(fetch_semis, "survey", return_value=0) as survey:
            fetch_semis.main(["--survey", "--anchors", str(self.anchors), "--corpus", "cars", "--root", str(self.root)])
        self.assertEqual(survey.call_args.args[1:], (anchor, "corpus_cars_survey.json"))
        with mock.patch.object(fetch_semis, "fetch_all_years", return_value=0) as fetch:
            fetch_semis.main(["--all-years", "--anchors", str(self.anchors), "--corpus", "cars", "--root", str(self.root)])
        self.assertEqual(fetch.call_args.args[1:], (anchor, "corpus_cars_manifest.json"))
        with mock.patch.object(fetch_semis, "verify", return_value=0) as verify:
            fetch_semis.main(["--verify", "--corpus", "cars", "--root", str(self.root)])
        self.assertEqual(verify.call_args.args[1:], ("corpus_cars_manifest.json",))

    def test_a_corpus_needs_its_anchor_file_and_a_fetch_mode(self):
        for argv in (["--all-years", "--corpus", "cars"], ["--anchors", str(self.anchors), "--corpus", "cars"],
                     ["--all-years", "--anchors", str(self.anchors), "--corpus", "Cars"]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                fetch_semis.main([*argv, "--root", str(self.root)])

    def test_a_key_another_corpus_holds_under_another_cik_is_refused(self):
        write_json(self.root / "corpus_cars_manifest.json", {"slots": {"ford_2020": {**ENTRY, "cik": "0000000001"}}})
        with self.assertRaises(LinkgraphError):
            fetch_semis.check_keys((Anchor("ford", "maker", "0000037996", "FORD"),), {"slots": {}}, self.root)
        fetch_semis.check_keys((Anchor("gm", "maker", "0001467858", "GENERAL MOTORS"),), {"slots": {}}, self.root)


class ReadersTest(unittest.TestCase):
    """Each reader of the fetched registrants takes a corpus manifest beside the semiconductor ones."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        write_json(self.root / "corpus_cars_manifest.json", {"schema": 1, "slots": {"ford_2020": ENTRY}})

    def test_the_master_knows_the_corpus_registrant(self):
        built = master.load(self.root, business_of=lambda key: key)
        self.assertIn("0000037996", {i.value for i in built.identifiers if i.scheme == "cik"})

    def test_the_research_master_stays_the_semiconductor_one(self):
        built = master.load(self.root, business_of=lambda key: key, with_corpora=False)
        self.assertNotIn("0000037996", {i.value for i in built.identifiers if i.scheme == "cik"})

    def test_the_loader_dates_the_corpus_filings(self):
        self.assertEqual(store_load.pinned_filings(self.root), {"ford": ["2020-02-05T21:00:00.000Z"]})

    def test_successions_and_pinned_slots_include_the_corpus(self):
        self.assertEqual(successions.anchor_keys(self.root / ALL_MANIFEST_NAME)["0000037996"], "ford")
        self.assertEqual(list(check_relations.pinned_slots(self.root)), ["ford_2020"])

    def test_the_resolver_fetch_looks_up_the_names_of_the_given_links(self):
        write_json(self.root / "corpus_cars_links.json", {"ford_2020": {"holdout": False, "links": [
            {"counterparty": "Acme Steel", "role": "supplier", "filing_date": "2020-02-05", "slot": "ford_2020"}]}})
        fetched = []

        def http_get(url, use_cache=True):
            fetched.append(url.rsplit("/", 1)[1])
            return b"{}"
        with mock.patch.object(resolve_semis, "ROOT", self.root), mock.patch.object(resolve_semis, "NAMES", self.root / "names"), \
                mock.patch.object(resolve_semis.transport, "http_get", http_get), \
                mock.patch.object(resolve_semis, "_candidate_names", lambda: {("acme", "steel"): {"0000000003"}}), \
                mock.patch.object(resolve_semis, "_pool", lambda: set()), \
                mock.patch.object(resolve_semis, "_sec_names", lambda keep: {}), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(resolve_semis.main(["--fetch", "--links", "corpus_cars_links.json"]), 0)
        self.assertEqual(sorted(fetched[2:]), ["CIK0000000003.json", "CIK0000037996.json"])

    def test_the_resolver_takes_links_only_with_fetch(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            resolve_semis.main(["--links", "corpus_cars_links.json"])


class SheetTest(unittest.TestCase):
    def test_a_corpus_sheet_draws_from_every_business_of_its_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                relations_sheet.main(["--draw-corpus", "cars", "--root", folder])
            write_json(root / "corpus_cars_manifest.json", {"slots": {
                "ford_2020": ENTRY, "gm_2020": {**ENTRY, "anchor": "gm"}, "vw_2020": {**ENTRY, "anchor": "vw", "status": "failed"}}})
            with mock.patch.object(relations_sheet, "draw_holdout", return_value=0) as draw:
                self.assertEqual(relations_sheet.main(["--draw-corpus", "cars", "--root", folder]), 0)
        self.assertEqual(draw.call_args.args[1:], (Path("labels/relations_corpus_cars.csv"), "corpus_cars_manifest.json",
                                                   {"ford", "gm"}, relations_sheet.CORPUS_SAMPLE_SEED, "c"))

    def test_the_arms_report_finds_each_corpus_sheet(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("relations_corpus_cars.csv", "relations_dev.csv", "relations_corpus_cars_pools.json"):
                write_json(Path(folder) / name, {})
            self.assertEqual(compare_arms.corpus_sheets(Path(folder)), ("relations_corpus_cars",))


class GraphTest(unittest.TestCase):
    def test_a_corpus_graph_holds_its_own_firms_and_no_semiconductor_one(self):
        from linkgraph.store.export import main as export_main
        from linkgraph.store.load import main as load_main
        ford_link = {"slot": "ford_2020", "anchor": "ford", "business": "ford", "issuer": "FORD MOTOR CO",
                     "issuer_cik": "0000037996", "filing_date": "2020-02-05", "available_at": "2020-02-05T21:30:00+00:00",
                     "counterparty": "Acme Steel", "role": "supplier", "status": "current", "exposure": "",
                     "quote": "Acme Steel supplies our steel", "narrative_id": "n1", "source": "text", "source_check": True}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            links = write_json(root / "corpus_cars_links.json", {"ford_2020": {"links": [ford_link]}})
            manifest = write_json(root / "corpus_cars_manifest.json", {"slots": {"ford_2020": ENTRY}})
            db, out = root / "graph" / "corpus_cars.sqlite", root / "graph" / "cars.gexf"
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(load_main(["--db", str(db), "--links", str(links), "--manifest", str(manifest),
                                            "--ingested-at", "2026-12-06T00:00:00+00:00"]), 0)
                self.assertEqual(export_main(["--db", str(db), "--cutoff", "2021-01-01", "--out", str(out),
                                              "--no-semantic"]), 0)
            import xml.etree.ElementTree as ElementTree
            labels = {node.get("label") for node in ElementTree.parse(out).iter() if node.tag.endswith("}node")}
        self.assertEqual(len(labels), 2, labels)
        self.assertTrue(any("ACME" in label.upper() for label in labels), labels)
        self.assertTrue(any("FORD" in label.upper() for label in labels), labels)


if __name__ == "__main__":
    unittest.main()
