"""Captions of old 8-K items as filers wrote them, beside Form 8-K's own wording."""

import unittest

from tests.test_8k_items_before_2004 import OLD_EXHIBITS
from tests.test_8k_sections import COVER, LONG, SIGNATURE, keys, narrative


class OldCaptionsTest(unittest.TestCase):
    def test_certifying_auditors_names_item_4(self):
        body = f"""{COVER}<p><b>Item 4. Changes in Registrant's Certifying Auditors</b></p><p>{LONG}</p>
<p><b>Item 7(c). Exhibits</b></p>{OLD_EXHIBITS}{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "item_4", "item_7", "signatures"])

    def test_employee_benefits_plans_names_item_11(self):
        body = f"""{COVER}<p><b>Item 11. Trading Under Registrant's Employee Benefits Plans</b></p><p>{LONG}</p>{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "item_11", "signatures"])

    def test_auditors_does_not_name_other_items(self):
        body = f"""{COVER}<p><b>Item 5. Report of Independent Auditors</b></p><p>{LONG}</p>{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "signatures"])


if __name__ == "__main__":
    unittest.main()
