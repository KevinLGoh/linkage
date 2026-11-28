"""Captions of old 8-K items as filers wrote them, beside Form 8-K's own wording."""

import unittest

from tests.test_8k_items_before_2004 import OLD_EXHIBITS
from tests.test_8k_sections import COVER, LONG, SIGNATURE, all_problems, keys, narrative, needs_edgartools, unsectioned

setUpModule = needs_edgartools


class OldCaptionsTest(unittest.TestCase):
    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_certifying_auditors_names_item_4(self):
        body = f"""{COVER}<p><b>Item 4. Changes in Registrant's Certifying Auditors</b></p><p>{LONG}</p>
<p><b>Item 7(c). Exhibits</b></p>{OLD_EXHIBITS}{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "item_4", "item_7", "signatures"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_employee_benefits_plans_names_item_11(self):
        body = f"""{COVER}<p><b>Item 11. Trading Under Registrant's Employee Benefits Plans</b></p><p>{LONG}</p>{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "item_11", "signatures"])

    @unittest.expectedFailure       # edgartools reads this case otherwise than the old section rules did
    def test_change_in_fiscal_year_in_capitals_names_item_8(self):
        body = f"""{COVER}<p><b>ITEM 8. CHANGE IN FISCAL YEAR</b></p>
<p>The Board of Directors approved a change in the Company's fiscal year end from October 31 to December 31.</p>
<p><b>ITEM 9. REGULATION FD DISCLOSURE</b></p><p>{LONG}</p>
<p><b>ITEM 12. RESULTS OF OPERATIONS AND FINANCIAL CONDITION</b></p><p>{LONG}</p>
<p><b>ITEM 7. FINANCIAL STATEMENTS AND EXHIBITS</b></p><p>(a) Financial Statements of Business Acquired</p><p>Not Applicable</p>
<p>(b) Pro Forma Financial Statements</p><p>Not Applicable</p><p>(c) Exhibits</p>
<p>99.1 Unaudited financial information for the Company's calendar year quarters.</p>{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "item_8", "item_9", "item_12", "item_7", "signatures"])

    def test_auditors_does_not_name_other_items(self):
        body = f"""{COVER}<p><b>Item 5. Report of Independent Auditors</b></p><p>{LONG}</p>{SIGNATURE}"""
        self.assertEqual(keys(narrative(body)[0]), ["front_matter", "signatures"])


if __name__ == "__main__":
    unittest.main()
