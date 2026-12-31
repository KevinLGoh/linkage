import unittest

from linkgraph.annotation import short_forms


class DefinedTest(unittest.TestCase):
    def test_a_quoted_or_unquoted_short_form_after_the_name_it_abbreviates(self):
        text = ("We rely on Taiwan Semiconductor Manufacturing Company Limited's (TSMC) process and on GLOBALFOUNDRIES Inc. "
                "(GF). Our distributor is Arrow Electronics, Inc. (“Arrow”).")
        self.assertEqual(short_forms.defined(text), {
            ("tsmc",): {"Taiwan Semiconductor Manufacturing Company Limited"},
            ("gf",): {"GLOBALFOUNDRIES Inc."},
            ("arrow",): {"Arrow Electronics, Inc."}})

    def test_letters_that_are_not_in_the_words_before_define_nothing(self):
        self.assertEqual(short_forms.defined('Another OEM ("LM Ericsson Telephone Company") and Acme (Note 5)'), {})

    def test_an_unquoted_aside_is_no_definition(self):
        text = "a tax charge (benefit) of (1) item; TowerJazz Texas, Inc. (formerly known as TJ Texas, Inc.)"
        self.assertEqual(short_forms.defined(text), {})

    def test_the_long_form_stays_inside_its_clause(self):
        self.assertEqual(short_forms.defined("United Micro; and Corp (UMC)"), {})
        self.assertEqual(short_forms.long_form("UMC", "foundries including United Microelectronics Corporation"),
                         "United Microelectronics Corporation")


class SubsidiaryNameTest(unittest.TestCase):
    def test_a_place_inside_the_name_stays_and_an_aside_after_it_goes(self):
        for row, name in (("AMD (EMEA) LTD", "AMD (EMEA) LTD"), ("Acme (Netherlands) B.V.(8)", "Acme (Netherlands) B.V."),
                          ("Acme (Bermuda) Ltd. (formerly Komag (Bermuda) Ltd.)", "Acme (Bermuda) Ltd."),
                          ("Acme (Cayman) Limited, a Cayman Islands company", "Acme (Cayman) Limited"),
                          ("Acme Technology (“AT”)", "Acme Technology"), ("Acme (Shanghai) Co., Ltd. {China (PRC)}", "Acme (Shanghai) Co., Ltd."),
                          ("Acme [Shanghai] Ltd. ⟨China⟩", "Acme [Shanghai] Ltd."), ("“{ }” Denotes jurisdiction", "")):
            self.assertEqual(short_forms.subsidiary_name(row), name)


if __name__ == "__main__":
    unittest.main()
