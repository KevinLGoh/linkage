"""Member labels come from the filing's label linkbase, read by edgartools from bytes in hand."""

import os
import tempfile
import unittest
from unittest import mock

from linkgraph.structured import member_labels

# Shaped like a Workiva label linkbase: locators into the filer's schema by element id, and several roles per element.
LINKBASE = b"""<?xml version="1.0" encoding="utf-8"?>
<link:linkbase xmlns:link="http://www.xbrl.org/2003/linkbase" xmlns:xlink="http://www.w3.org/1999/xlink"
               xmlns:xml="http://www.w3.org/XML/1998/namespace">
 <link:labelLink xlink:type="extended" xlink:role="http://www.xbrl.org/2003/role/link">
  <link:loc xlink:type="locator" xlink:href="crus-20240330.xsd#crus_AppleIncMember" xlink:label="loc_apple"/>
  <link:label xlink:type="resource" xlink:label="lab_apple" xlink:role="http://www.xbrl.org/2003/role/terseLabel" xml:lang="en-US">Apple</link:label>
  <link:label xlink:type="resource" xlink:label="lab_apple" xlink:role="http://www.xbrl.org/2003/role/label" xml:lang="en-US">Apple Inc. [Member]</link:label>
  <link:label xlink:type="resource" xlink:label="lab_apple" xlink:role="http://www.xbrl.org/2003/role/documentation" xml:lang="en-US">A customer.</link:label>
  <link:labelArc xlink:type="arc" xlink:arcrole="http://www.xbrl.org/2003/arcrole/concept-label" xlink:from="loc_apple" xlink:to="lab_apple"/>
  <link:loc xlink:type="locator" xlink:href="crus-20240330.xsd#LamAndAmatMember" xlink:label="loc_group"/>
  <link:label xlink:type="resource" xlink:label="lab_group" xlink:role="http://www.xbrl.org/2003/role/label" xml:lang="en-US">Lam Research Corporation and Applied Materials, Inc. [Member]</link:label>
  <link:labelArc xlink:type="arc" xlink:arcrole="http://www.xbrl.org/2003/arcrole/concept-label" xlink:from="loc_group" xlink:to="lab_group"/>
 </link:labelLink>
</link:linkbase>"""


class MemberLabels(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": f"{directory.name}/data", "EDGAR_CACHE_DIR": f"{directory.name}/cache"})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_standard_label_is_kept_under_the_element_id(self):
        self.assertEqual(member_labels.standard_labels(LINKBASE),
                         {"crus_AppleIncMember": "Apple Inc. [Member]",
                          "LamAndAmatMember": "Lam Research Corporation and Applied Materials, Inc. [Member]"})

    def test_a_member_s_label_is_found_by_its_prefixed_id_or_its_local_name(self):
        labels = member_labels.standard_labels(LINKBASE)
        self.assertEqual(member_labels.member_label("crus:AppleIncMember", labels), "Apple Inc.")
        self.assertEqual(member_labels.member_label("crus:LamAndAmatMember", labels), "Lam Research Corporation and Applied Materials, Inc.")
        self.assertIsNone(member_labels.member_label("crus:CustomerAMember", labels))

    def test_a_local_name_shared_by_two_elements_gives_no_label(self):
        labels = {"a_CustomerAMember": "Customer A [Member]", "b_CustomerAMember": "Customer A2 [Member]"}
        self.assertIsNone(member_labels.member_label("c:CustomerAMember", labels))


if __name__ == "__main__":
    unittest.main()
