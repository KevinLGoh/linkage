"""The Gate 1 evaluation sheets: seeded draws, exclusions, allocation, the existing checker's format, and the freeze."""

import contextlib
import csv
import io
import json
import math
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from linkgraph.annotation import check_relations, eval_sheets, resolve_semis, score_relations
from linkgraph.annotation.relations_sheet import COLUMNS, HOLDOUT_FRAME_SIZES, rules_sha256
from linkgraph.extract import arm_tags

from . import hints

FILING = """<html><body>
<p><b>PART I</b></p><p><b>Item 1. Business</b></p>
<p>We sell our products to equipment makers and distributors around the world, and we rely on outside foundries in {year}.</p>
<p>Sales to Apple Inc. accounted for 25% of our net revenue in fiscal {year}, and we expect that to continue.</p>
<table><tr><td>Customer</td><td>{year}</td></tr><tr><td>Apple Inc.</td><td>25%</td></tr></table>
<p><b>Item 1A. Risk Factors</b></p><p>Our business at {name} depends on a small number of customers and the loss of one would hurt.</p>
<p><b>Item 2. Properties</b></p><p>We lease our headquarters in San Jose, California, a building of about fifty thousand feet.</p>
<p><b>Item 7. Management's Discussion and Analysis</b></p><p>Revenue at {name} rose in {year} on demand from our largest customer.</p>
<p><b>Item 8. Financial Statements</b></p><p>One customer accounted for 25% of revenue and 30% of receivables at {name} in {year}.</p>
</body></html>"""
NAMES = ("acme", "zeta", "orion")


def row(frame, registrant, band="2018-2020", text=None, slot=None):
    slot = slot or f"{registrant}_{band[:4]}"
    return {"frame": frame, "registrant": registrant, "year_band": band, "anchor_role": "designer", "form": "10-K", "slot": slot,
            "filing_date": f"{band[:4]}-02-01", "issuer": registrant.upper(), "document": "x.htm", "section": "item_1", "heading": "",
            "narrative_id": "n", "text": text or f"{frame} {registrant} {band} passage {id(object())}"}


def population(counts):
    """Rows by (frame, registrant, band) with distinct texts."""
    out = []
    for (frame, registrant, band), n in sorted(counts.items()):
        out += [row(frame, registrant, band, f"{frame} {registrant} {band} passage number {i}") for i in range(n)]
    return out


def no_exclusions():
    return eval_sheets.Exclusions(registrants=set(eval_sheets.TUNED_REGISTRANTS))


class AllocateTest(unittest.TestCase):
    def test_proportional_by_largest_remainder(self):
        self.assertEqual(eval_sheets.allocate(10, {"a": 1, "b": 1, "c": 1}, {"a": 9, "b": 9, "c": 9}), {"a": 4, "b": 3, "c": 3})
        self.assertEqual(eval_sheets.allocate(7, {"a": 3, "b": 1}, {"a": 100, "b": 100}), {"a": 5, "b": 2})

    def test_a_capped_key_passes_its_excess_on(self):
        self.assertEqual(eval_sheets.allocate(10, {"a": 8, "b": 1, "c": 1}, {"a": 4, "b": 9, "c": 9}), {"a": 4, "b": 3, "c": 3})

    def test_never_more_than_the_caps(self):
        self.assertEqual(eval_sheets.allocate(50, {"a": 1, "b": 1}, {"a": 2, "b": 3}), {"a": 2, "b": 3})

    def test_registrant_cap_holds_unless_the_others_cannot_fill(self):
        pools = {f"r{i}": 10 for i in range(12)} | {"big": 500}
        out = eval_sheets.capped_allocation(100, pools)
        self.assertEqual(sum(out.values()), 100)
        self.assertEqual(out["big"], 10)
        small = eval_sheets.capped_allocation(100, {"big": 500, "r1": 5})
        self.assertEqual(small, {"big": 95, "r1": 5})


class RelationsDrawTest(unittest.TestCase):
    def setUp(self):
        counts = {}
        for frame in HOLDOUT_FRAME_SIZES:
            for i, registrant in enumerate(("acme", "zeta", "orion", "nova")):
                for band in ("2009-2011", "2018-2020"):
                    counts[(frame, registrant, band)] = 20 + 7 * i + (5 if band == "2018-2020" else 0)
        counts[("random", "acme", "2018-2020")] = 900
        self.population = population(counts)

    def test_same_seed_same_sheet_byte_for_byte(self):
        one = tempfile.TemporaryDirectory()
        two = tempfile.TemporaryDirectory()
        self.addCleanup(one.cleanup)
        self.addCleanup(two.cleanup)
        for directory in (one.name, two.name):
            draw = eval_sheets.draw_relations(list(self.population), no_exclusions(), 120, seed=7)
            eval_sheets.write_relations(Path(directory), "eval", draw, "2026-12-01")
        for name in ("relations_eval.csv", "relations_eval_pools.json", "predictions_rules_eval.json", "relations_eval_arm_tags.json"):
            self.assertEqual((Path(one.name) / name).read_bytes(), (Path(two.name) / name).read_bytes(), name)
        other = eval_sheets.draw_relations(list(self.population), no_exclusions(), 120, seed=8)
        self.assertNotEqual([r["text"] for r in other.rows], [r["text"] for r in draw.rows])

    def test_allocation_as_documented(self):
        size = 120
        draw = eval_sheets.draw_relations(list(self.population), no_exclusions(), size, seed=1)
        pools = draw.pools["pool_sizes"]
        frames = Counter(r["frame"] for r in draw.rows)
        self.assertEqual(dict(frames), {f: n for f, n in eval_sheets.allocate(size, HOLDOUT_FRAME_SIZES, pools).items() if n})
        for frame, n in frames.items():
            by_registrant = Counter(r["registrant"] for r in draw.rows if r["frame"] == frame)
            registrant_pools = Counter(r["registrant"] for r in self.population if r["frame"] == frame)
            self.assertEqual(dict(by_registrant), eval_sheets.capped_allocation(n, registrant_pools))
            self.assertLessEqual(max(by_registrant.values()), max(math.ceil(n * eval_sheets.REGISTRANT_SHARE), math.ceil(n / 4)))
            for registrant, quota in by_registrant.items():
                bands = Counter(r["year_band"] for r in draw.rows if r["frame"] == frame and r["registrant"] == registrant)
                band_pools = Counter(r["year_band"] for r in self.population if r["frame"] == frame and r["registrant"] == registrant)
                self.assertEqual(dict(bands), {b: k for b, k in eval_sheets.allocate(quota, band_pools, band_pools).items() if k})
        self.assertEqual(draw.pools["allocation"]["random"]["registrants"]["acme"]["pool"], 920)

    def test_weights_are_cell_pool_over_cell_drawn(self):
        draw = eval_sheets.draw_relations(list(self.population), no_exclusions(), 120, seed=1)
        cells = Counter((r["frame"], r["registrant"], r["year_band"]) for r in draw.rows)
        pools = Counter((r["frame"], r["registrant"], r["year_band"]) for r in self.population)
        for r in draw.rows:
            cell = (r["frame"], r["registrant"], r["year_band"])
            self.assertAlmostEqual(draw.pools["rows"][r["row_id"]]["weight"], pools[cell] / cells[cell])

    def test_a_small_frame_gives_its_whole_pool_and_the_rest_moves(self):
        rows = population({("ex21", "acme", "2018-2020"): 2, ("random", "acme", "2018-2020"): 50, ("hard", "zeta", "2018-2020"): 50})
        draw = eval_sheets.draw_relations(rows, no_exclusions(), 30, seed=1)
        frames = Counter(r["frame"] for r in draw.rows)
        self.assertEqual(frames["ex21"], 2)
        self.assertEqual(sum(frames.values()), 30)


class ExclusionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.sheet = self.dir / "relations_old.csv"
        with self.sheet.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=COLUMNS)
            writer.writeheader()
            writer.writerow({**dict.fromkeys(COLUMNS, ""), "row_id": "f001", "frame": "random", "slot": "zeta_2018",
                             "text": "Sales to Apple accounted for 25% of revenue in 2019.", "relationships": "none"})
        self.slots = {"zeta_2018": {"slot": "zeta_2018", "anchor": "zeta", "accession": "A-1"},
                      "zeta_2019": {"slot": "zeta_2019", "anchor": "zeta", "accession": "A-2"}}

    def test_filings_registrants_and_passages_on_a_sheet_are_left_out(self):
        exclusions = eval_sheets.read_exclusions([self.sheet], self.slots, ["orion"])
        manifest = {"slots": {
            "zeta_2018": {"slot": "zeta_2018", "anchor": "zeta", "accession": "A-1", "status": "ok"},
            "copy_2018": {"slot": "copy_2018", "anchor": "copy", "accession": "A-1", "status": "ok"},
            "zeta_2019": {"slot": "zeta_2019", "anchor": "zeta", "accession": "A-2", "status": "ok"},
            "orion_2019": {"slot": "orion_2019", "anchor": "orion", "accession": "A-3", "status": "ok"},
            "lam_2019": {"slot": "lam_2019", "anchor": "lam", "accession": "A-4", "status": "ok"},
            "avago_2015": {"slot": "avago_2015", "anchor": "avago", "accession": "A-5", "status": "ok"}}}
        self.assertEqual([e["slot"] for e in eval_sheets.eligible_entries(manifest, exclusions)], ["zeta_2019"])
        self.assertEqual(exclusions.sheet_registrants, {"zeta"})
        self.assertTrue(exclusions.passage("Sales to  Apple accounted for 25% of revenue in 2019."))
        self.assertTrue(exclusions.passage("Sales to Apple accounted for 31% of revenue in 2021."))
        self.assertFalse(exclusions.passage("Sales to Samsung accounted for 25% of revenue in 2019."))

    def test_no_drawn_row_repeats_an_excluded_or_drawn_passage(self):
        exclusions = eval_sheets.read_exclusions([self.sheet], self.slots)
        rows = population({("random", "zeta", "2018-2020"): 30})
        rows += [row("random", "zeta", text="Sales to Apple accounted for 18% of revenue in 2020.")]
        rows += [row("random", "zeta", text="A boilerplate passage repeated each year.", slot=f"zeta_{y}") for y in (2018, 2019, 2020)]
        draw = eval_sheets.draw_relations(rows, exclusions, 1000, seed=3)
        texts = [r["text"] for r in draw.rows]
        self.assertEqual(len(texts), 31)
        self.assertEqual(len(set(texts)), 31)
        self.assertNotIn("Sales to Apple accounted for 18% of revenue in 2020.", texts)
        self.assertEqual(draw.pools["pool_sizes"]["random"], 31)

    def test_a_missing_sheet_stops_the_draw(self):
        with self.assertRaises(SystemExit):
            eval_sheets.read_exclusions([self.dir / "nope.csv"], self.slots)

    def test_tuned_registrants_are_always_excluded(self):
        self.assertTrue({"lam", "qualcomm", "broadcom", "marvell"} <= eval_sheets.TUNED_REGISTRANTS)
        self.assertFalse({"lattice", "fairchild", "diodes"} & eval_sheets.TUNED_REGISTRANTS)


class CorpusTest(unittest.TestCase):
    """End to end on three tiny filings: the command line, the existing checker and scorer, the freeze, and what is written."""

    def setUp(self):
        # edgartools is not asked here: the sections come from the filings' own item headings, and no table has a
        # header named.
        stand_in = mock.patch("linkgraph.pipeline._asked", hints.asked)
        stand_in.start()
        self.addCleanup(stand_in.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.root, self.out = self.base / "root", self.base / "out"
        slots = {}
        for i, name in enumerate(NAMES):
            for year in (2010, 2019):
                slot = f"{name}_{year}"
                path = self.root / "filings" / slot / "x.htm"
                path.parent.mkdir(parents=True)
                path.write_text(FILING.format(name=name.title(), year=year), encoding="utf-8")
                slots[slot] = {"slot": slot, "anchor": name, "cik": f"{i + 1:010d}", "accession": f"000000000{i}-{year % 100}-000001",
                               "company": f"{name.upper()} CORP", "filing_date": f"{year}-02-01", "form": "10-K", "role": "designer",
                               "status": "ok", "documents": [{"path": f"filings/{slot}/x.htm", "name": "x.htm", "type": "10-K",
                                                              "url": f"https://www.sec.gov/Archives/edgar/data/{i + 1}/x/x.htm"}]}
        (self.root / "semis_all_manifest.json").write_text(json.dumps({"slots": slots}))
        (self.root / "semis_all_links.json").write_text(json.dumps({"acme_2019": {"links": [{"counterparty": "Apple Inc."}]}}))
        self.labels = self.root / "labels"
        self.labels.mkdir()
        for name in eval_sheets.LABELLED_SHEETS:
            with (self.labels / name).open("w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=COLUMNS)
                writer.writeheader()
                if name == "relations_fresh.csv":
                    writer.writerow({**dict.fromkeys(COLUMNS, ""), "row_id": "f001", "frame": "random", "slot": "orion_2010",
                                     "text": "Revenue at Acme rose in 2019 on demand from our largest customer.", "relationships": "none"})

    def snapshot(self, top):
        return {str(p.relative_to(top)): p.read_bytes() for p in sorted(top.rglob("*")) if p.is_file()}

    def run_main(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = eval_sheets.main([*argv, "--root", str(self.root), "--labels", str(self.labels), "--out", str(self.out)])
        return code, out.getvalue()

    def test_relations_sheet_end_to_end(self):
        before = self.snapshot(self.root)
        code, printed = self.run_main("relations", "--size", "500")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()),
                         ["predictions_rules_eval.json", "relations_eval.csv", "relations_eval_arm_tags.json", "relations_eval_pools.json"])
        self.assertIn("Eligible: 5 filings of 3 businesses", printed)
        sheet = self.out / "relations_eval.csv"
        self.assertEqual(sheet.read_text(encoding="utf-8").splitlines()[0], ",".join(COLUMNS))
        rows = check_relations.read_sheet(sheet)
        self.assertTrue(rows)
        self.assertNotIn("orion_2010", {r["slot"] for r in rows})
        self.assertNotIn("Revenue at Acme rose in 2019 on demand from our largest customer.", {r["text"] for r in rows})
        self.assertTrue(all(r["relationships"] == "" and r["notes"] == "" for r in rows))
        self.assertEqual(check_relations.problems(rows, self.root), ([], 0))
        self.assertEqual(len({r["text"] for r in rows}), len(rows))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(score_relations.main([str(sheet)]), 1)
        self.assertIn("None of the", out.getvalue())
        frozen = json.loads((self.out / "predictions_rules_eval.json").read_text())
        self.assertEqual(frozen["rules_sha256"], rules_sha256())
        self.assertEqual(set(frozen["predictions"]), {r["row_id"] for r in rows if r["frame"] != "ex21"})
        self.assertTrue(any(frozen["predictions"].values()))
        eligibility = json.loads((self.out / "relations_eval_pools.json").read_text())["eligibility"]
        self.assertEqual((eligibility["filings"], eligibility["businesses"]), (5, sorted(NAMES)))
        tags = json.loads((self.out / "relations_eval_arm_tags.json").read_text())
        self.assertEqual(tags["tags"], arm_tags.current())
        self.assertEqual(tags["rules_sha256"], rules_sha256())
        with self.assertRaises(SystemExit):
            self.run_main("relations", "--size", "500")
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_main("relations", "--size", "200", "--name", "small")

    def test_recall_sheet_end_to_end(self):
        before = self.snapshot(self.root)
        code, _ = self.run_main("recall", "--documents", "2", "--item-sections")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(self.root), before)
        self.assertEqual(sorted(p.name for p in self.out.iterdir()), ["predictions_rules_recall.json", "relations_recall.csv",
                                                                       "relations_recall_arm_tags.json", "relations_recall_documents.json"])
        rows = check_relations.read_sheet(self.out / "relations_recall.csv")
        documents = json.loads((self.out / "relations_recall_documents.json").read_text())["documents"]
        self.assertEqual(len(documents), 2)
        self.assertEqual(len({d["registrant"] for d in documents}), 2)
        self.assertEqual({d["year_band"] for d in documents}, {"2009-2011", "2018-2020"})
        self.assertEqual([r["slot"] for r in rows], sorted((r["slot"] for r in rows), key=[d["slot"] for d in documents].index))
        self.assertEqual({r["section"] for r in rows}, {"item_1", "item_1a", "item_7", "item_8"})
        self.assertEqual(Counter(r["frame"] for r in rows), Counter({"recall": 10, "tables": 2}))
        self.assertTrue(all(r["relationships"] == "" and r["notes"] == "" for r in rows))
        self.assertEqual(check_relations.problems(rows, self.root), ([], 0))
        frozen = json.loads((self.out / "predictions_rules_recall.json").read_text())
        self.assertEqual(frozen["predictions"][next(r["row_id"] for r in rows if r["frame"] == "tables")], [])
        self.assertIn("pipeline_links", json.loads((self.out / "relations_recall_documents.json").read_text()))
        self.assertEqual(json.loads((self.out / "relations_recall_arm_tags.json").read_text())["tags"], arm_tags.current())

    def test_recall_lists_every_section_by_default(self):
        self.run_main("recall", "--documents", "1")
        rows = check_relations.read_sheet(self.out / "relations_recall.csv")
        self.assertEqual({r["section"] for r in rows}, {"item_1", "item_1a", "item_2", "item_7", "item_8"})
        documents = json.loads((self.out / "relations_recall_documents.json").read_text())
        self.assertTrue(documents["all_sections"])

    def test_resolution_sheet_end_to_end(self):
        (self.root / "semis_all_links.json").write_text(json.dumps({"acme_2019": {"links": [
            {"counterparty": "Apple Inc.", "role": "customer", "filing_date": "2019-02-01"},
            {"counterparty": "Apple", "role": "customer", "filing_date": "2019-02-01"},
            {"counterparty": "Diodes Incorporated", "role": "supplier", "filing_date": "2019-02-01"},
            {"counterparty": "Zeta Holdings", "role": "subsidiary", "filing_date": "2019-02-01"},
            {"counterparty": "Samsung Electronics", "role": "customer", "filing_date": "2012-02-01"}]}}))
        with (self.labels / "resolution_dev.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=resolve_semis.COLUMNS)
            writer.writeheader()
            writer.writerow({**dict.fromkeys(resolve_semis.COLUMNS, ""), "mention": "Apple", "verdict": "right"})
            writer.writerow({**dict.fromkeys(resolve_semis.COLUMNS, ""), "mention": "Diodes", "verdict": "right"})

        def fake(found):
            rows = resolve_semis.resolve(found, {("samsung", "electronics"): {"0000000009"}})
            return rows, {"inputs_sha256": {}, "candidates_without_history": {}}
        before = self.snapshot(self.root)
        with mock.patch.object(eval_sheets, "resolve_with_current_code", fake):
            code, _ = self.run_main("resolution")
        self.assertEqual(code, 0)
        self.assertEqual(self.snapshot(self.root), before)
        with (self.out / "resolution_eval.csv").open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(list(rows[0]), list(resolve_semis.COLUMNS))
        self.assertEqual([r["mention"] for r in rows], ["Samsung Electronics"])
        self.assertTrue(all(r["verdict"] == "" and r["notes"] == "" for r in rows))
        freeze = json.loads((self.out / "resolution_eval_freeze.json").read_text())
        self.assertEqual(freeze["predictions"]["Samsung Electronics"]["cik"], "0000000009")
        self.assertEqual(set(freeze["resolver_sha256"]), set(eval_sheets.RESOLVER_SOURCES))

        def unsaved(found):
            rows, record = fake(found)
            return rows, {**record, "candidates_without_history": {"Samsung Electronics": ["0000000009"]}}
        with mock.patch.object(eval_sheets, "resolve_with_current_code", unsaved), self.assertRaises(SystemExit):
            self.run_main("resolution", "--name", "other")
        self.assertFalse((self.out / "resolution_other.csv").exists())
        with mock.patch.object(eval_sheets, "resolve_with_current_code", unsaved):
            self.assertEqual(self.run_main("resolution", "--name", "other", "--allow-missing-histories")[0], 0)
        self.assertIn("Samsung Electronics", json.loads((self.out / "resolution_other_freeze.json").read_text())["candidates_without_history"])


class ResolutionDrawTest(unittest.TestCase):
    def test_a_sample_is_in_proportion_to_the_year_bands(self):
        found = {(f"firm{i}",): {"variants": Counter({f"Firm{i}": 1}), "roles": {"customer"},
                                 "first_filing": "2010-01-01" if i < 30 else "2020-01-01"} for i in range(40)}
        one = eval_sheets.draw_mentions(found, set(), 20, seed=5)
        self.assertEqual(one, eval_sheets.draw_mentions(found, set(), 20, seed=5))
        self.assertEqual(Counter(v["first_filing"] for v in one.values()), Counter({"2010-01-01": 15, "2020-01-01": 5}))
        self.assertEqual(len(eval_sheets.draw_mentions(found, {("firm1",)}, 0)), 39)

    def test_score_resolution_reads_the_given_sheet(self):
        seen = []
        with mock.patch.object(resolve_semis, "score", lambda with_past: seen.append(resolve_semis.SHEET) or 0):
            self.assertEqual(eval_sheets.score_resolution(Path("elsewhere.csv")), 0)
        self.assertEqual(seen, [Path("elsewhere.csv")])
        self.assertNotEqual(resolve_semis.SHEET, Path("elsewhere.csv"))


class DocumentsTest(unittest.TestCase):
    def test_equal_numbers_per_band_and_no_registrant_twice(self):
        entries = [{"slot": f"{n}_{y}", "anchor": n, "filing_date": f"{y}-03-01"} for n in ("a", "b", "c", "d") for y in range(2009, 2021)]
        chosen = eval_sheets.draw_documents(entries, 4, seed=2)
        self.assertEqual(chosen, eval_sheets.draw_documents(entries, 4, seed=2))
        self.assertEqual(Counter(eval_sheets.year_band(e["filing_date"]) for e in chosen),
                         Counter({"2009-2011": 1, "2012-2014": 1, "2015-2017": 1, "2018-2020": 1}))
        self.assertEqual(len({e["anchor"] for e in chosen}), 4)


if __name__ == "__main__":
    unittest.main()
