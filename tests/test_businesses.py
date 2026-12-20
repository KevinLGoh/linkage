"""Which businesses are kept apart for the holdout sheets, and which filings are pinned."""

import json
import random
import tempfile
import unittest
from pathlib import Path

from linkgraph.annotation import businesses
from linkgraph.annotation.check_relations import pinned_slots
from linkgraph.annotation.fetch_semis import ANCHORS, PROTOTYPE_ANCHORS


def manifest(*anchors):
    return {"slots": {f"{a}_2019": {"slot": f"{a}_2019", "anchor": a, "status": "ok"} for a in anchors}}


class HeldOutTest(unittest.TestCase):
    def test_the_pinned_holdout_is_the_seeded_draw_from_its_recorded_list(self):
        pin = businesses._held_out()
        drawn = random.Random(pin["seed"]).sample(sorted(set(pin["drawn_from"])), len(pin["holdout"]))
        self.assertEqual(set(drawn), set(pin["holdout"]))
        self.assertEqual(businesses.holdout_businesses(), set(pin["holdout"]))

    def test_the_pinned_fresh_set_is_the_prototype_businesses_and_shares_none_with_the_core(self):
        self.assertEqual(businesses.fresh_businesses(), {businesses.business(a.key) for a in PROTOTYPE_ANCHORS})
        self.assertFalse(businesses.fresh_businesses() & {businesses.business(a.key) for a in ANCHORS})


class PinnedSlotsTest(unittest.TestCase):
    def test_both_manifests_are_read_once_fetched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "semis_manifest.json").write_text(json.dumps(manifest("lam")))
            self.assertEqual(list(pinned_slots(root)), ["lam_2019"])
            (root / "semis_all_manifest.json").write_text(json.dumps(manifest("lam", "lattice")))
            self.assertEqual(sorted(pinned_slots(root)), ["lam_2019", "lattice_2019"])


if __name__ == "__main__":
    unittest.main()
