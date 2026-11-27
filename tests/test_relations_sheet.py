"""Which filings each labelling sheet draws from."""

import unittest
from pathlib import Path

from linkgraph.annotation import relations_sheet


def manifest(*anchors):
    return {"slots": {f"{a}_2019": {"slot": f"{a}_2019", "anchor": a, "status": "ok"} for a in anchors}}


class SelectEntriesTest(unittest.TestCase):
    def setUp(self):
        self.held = sorted(relations_sheet.holdout_businesses())
        self.fresh = sorted(relations_sheet.fresh_businesses())

    def anchors(self, **kw):
        return [e["anchor"] for e in relations_sheet.select_entries(manifest("lam", "avago", self.held[0], self.fresh[0]), **kw)]

    def test_development_holdout_and_fresh_are_apart(self):
        self.assertEqual(self.anchors(), ["avago", "lam"])
        self.assertEqual(self.anchors(held_out=True), [self.held[0]])
        self.assertEqual(self.anchors(businesses=relations_sheet.fresh_businesses()), [self.fresh[0]])

    def test_the_fresh_set_shares_no_business_with_the_first_two(self):
        core = {relations_sheet.business(a.key) for a in relations_sheet.ANCHORS}
        self.assertFalse(relations_sheet.fresh_businesses() & core)

    def test_a_filing_not_pinned_is_never_drawn(self):
        data = manifest("lam")
        data["slots"]["lam_2019"]["status"] = "failed"
        self.assertEqual(relations_sheet.select_entries(data), [])


class PinnedSlotsTest(unittest.TestCase):
    def test_both_manifests_are_read_once_fetched(self):
        import json
        import tempfile
        from linkgraph.annotation.check_relations import pinned_slots
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "semis_manifest.json").write_text(json.dumps(manifest("lam")))
            self.assertEqual(list(pinned_slots(root)), ["lam_2019"])
            (root / "semis_all_manifest.json").write_text(json.dumps(manifest("lam", "lattice")))
            self.assertEqual(sorted(pinned_slots(root)), ["lam_2019", "lattice_2019"])


if __name__ == "__main__":
    unittest.main()
