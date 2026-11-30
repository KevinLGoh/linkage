"""The production name key strips ISO 20275 forms from the end of a name only, and the loader and resolver read it."""

import unittest

from linkgraph.annotation import resolve_semis
from linkgraph.annotation.score_relations import words as frozen_words
from linkgraph.reference.names import legal_form, same_firm, without_legal_form, words
from linkgraph.store.load import form_family


class Words(unittest.TestCase):
    def test_forms_go_from_the_end_as_many_as_there_are(self):
        self.assertEqual(words("Hon Hai Precision Industry Co., Ltd."), ("hon", "hai", "precision", "industry"))
        self.assertEqual(words("NXP Semiconductors N.V."), ("nxp", "semiconductors"))
        self.assertEqual(words("Tokyo Electron K.K."), ("tokyo", "electron"))
        self.assertEqual(words("The Boeing Company Limited"), ("boeing",))

    def test_a_form_inside_a_name_is_a_word(self):
        self.assertEqual(words("SA Recycling LLC"), ("sa", "recycling"))
        self.assertEqual(words("AG Mortgage Investment Trust, Inc."), ("ag", "mortgage", "investment", "trust"))
        self.assertEqual(frozen_words("SA Recycling LLC"), ("recycling",))

    def test_a_key_without_a_form_is_unchanged_and_stripping_twice_changes_nothing(self):
        key = words("Applied Materials, Inc.")
        self.assertEqual(without_legal_form(key), key)
        self.assertEqual(without_legal_form(("asml", "holding", "n", "v")), ("asml", "holding"))

    def test_the_last_form_is_the_names_form(self):
        self.assertEqual(legal_form("Foxconn Technology Co., Ltd."), ("co", "ltd"))
        self.assertEqual(legal_form("Foxconn Technology Co. Pte. Ltd."), ("pte", "ltd"))
        self.assertIsNone(legal_form("Foxconn Technology"))

    def test_same_firm_matches_first_words_and_a_plural(self):
        self.assertTrue(same_firm("Applied Material", "Applied Materials, Inc."))
        self.assertTrue(same_firm("SK", "SK hynix Inc."))
        self.assertFalse(same_firm("Inc.", "Intel Corp"))


class Users(unittest.TestCase):
    def test_the_family_comes_from_the_form_the_name_ends_in(self):
        self.assertEqual(form_family("Broadcom Ltd"), "foreign")
        self.assertEqual(form_family("BROADCOM CORP /CA/"), "us")
        self.assertIsNone(form_family("Foxconn Co"))                         # US and China
        self.assertIsNone(form_family("Broadcom"))
        self.assertEqual(form_family("Lam Research Corporation Applied Materials Inc And ASML Holding NV"), "foreign")

    def test_a_registrant_and_a_mention_meet_without_their_forms(self):
        self.assertEqual(resolve_semis.registrant_words("DIODES INC /DEL/"), resolve_semis.registrant_words("Diodes Incorporated"))
        self.assertEqual(resolve_semis.registrant_words("NXP SEMICONDUCTORS N.V."), ("nxp", "semiconductors"))
        self.assertEqual(resolve_semis._matchable(("nxp", "semiconductors", "n", "v")), ("nxp", "semiconductors"))


if __name__ == "__main__":
    unittest.main()
