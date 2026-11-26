"""The one number of a base left unplaced goes to the one exhibit of that base left, only where the index page lists that base as
bare exhibits, as many as the numbers the filing names, and every other number is matched to its own exhibit by the number it
prints or its description. Nothing is fetched."""

import unittest

from linkgraph.core.errors import LinkgraphError
from linkgraph.documents import loader
from tests.test_exhibits_descriptions import BARE, ITEMS, asking
from tests.test_exhibits_links import SIGNED, result

THREE = ITEMS.replace(SIGNED, "<p>99.3 Presentation slides</p>" + SIGNED)


def links(body=ITEMS, listing=BARE, numbers=None, releases=None):
    numbers = numbers or {}

    def own(name):
        if isinstance(numbers.get(name), Exception):
            raise numbers[name]
        return numbers.get(name)
    return loader.item_links(result(body), listing, None, own, asking(releases or {})[0])


class EliminationTest(unittest.TestCase):
    def test_the_one_left_after_a_printed_number(self):
        found = links(numbers={"press.htm": (99, "2")})
        self.assertEqual(found.bases, {"item_5": {"res.htm": loader.BASIS_ELIMINATION},
                                       "item_7": {"res.htm": loader.BASIS_ELIMINATION, "press.htm": loader.BASIS_EXHIBIT_HEADING}})
        self.assertEqual(found.notes, (
            "res.htm prints no number of its own; it is matched to Exhibit 99.1 by elimination: the index page lists 2 bare EX-99s, "
            "the filing names exactly Exhibits 99.1, 99.2, and the others are matched (press.htm to Exhibit 99.2 by the number it "
            "prints), so res.htm is the one left",))

    def test_the_one_left_of_three(self):
        listing = BARE + [("EX-99", "slides.htm")]
        found = links(THREE, listing, {"slides.htm": (99, "3")}, {"press.htm": True})
        self.assertEqual(found.bases["item_7"], {"res.htm": loader.BASIS_ELIMINATION, "press.htm": loader.BASIS_DESCRIPTION,
                                                 "slides.htm": loader.BASIS_EXHIBIT_HEADING})

    def test_nothing_is_left_to_a_guess(self):
        listing = BARE + [("EX-99", "slides.htm")]
        cases = {"two exhibits left": (THREE, listing, {}, {"press.htm": True}),
                 "more exhibits than numbers": (ITEMS, listing, {}, {"press.htm": True}),
                 "more numbers than exhibits": (THREE, BARE, {}, {"press.htm": True}),
                 "none matched": (ITEMS, BARE, {}, {}),
                 "the one left prints another number": (ITEMS, BARE, {"res.htm": (99, "7")}, {"press.htm": True}),
                 "the one left could not be read": (ITEMS, BARE, {"res.htm": LinkgraphError("not read")}, {"press.htm": True}),
                 "one listed with a part": (ITEMS, [("EX-99", "res.htm"), ("EX-99.3", "press.htm")], {}, {"press.htm": True})}
        for case, (body, listed, numbers, releases) in cases.items():
            with self.subTest(case):
                found = links(body, listed, numbers, releases)
                self.assertNotIn(loader.BASIS_ELIMINATION, {basis for item in found.bases.values() for basis in item.values()})
                self.assertFalse(any("by elimination" in note for note in found.notes))

    def test_another_unplaced_number_stops_it(self):
        body = ITEMS.replace("hereto.", "hereto, and the slides as Exhibit 10.2.")
        found = links(body, BARE + [("EX-10", "a.htm"), ("EX-10", "b.htm")], {}, {"press.htm": True})
        self.assertEqual(found.bases["item_5"], {})
        self.assertEqual(found.bases["item_7"], {"press.htm": loader.BASIS_DESCRIPTION})


if __name__ == "__main__":
    unittest.main()
