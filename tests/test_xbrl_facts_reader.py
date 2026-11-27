"""The local XBRL fact reader on hand-written documents: nil facts by namespace, and figures written as words."""

import unittest
from decimal import Decimal

from linkgraph.xbrl.facts import apply_transform, parse_inline_xbrl, parse_xbrl_instance

XSI = "http://www.w3.org/2001/XMLSchema-instance"
XSD = "http://www.w3.org/2001/XMLSchema"
RESOURCES = """<xbrli:context id="c-1"><xbrli:entity><xbrli:identifier scheme="http://www.sec.gov/CIK">0000000001</xbrli:identifier>
</xbrli:entity><xbrli:period><xbrli:instant>2025-12-31</xbrli:instant></xbrli:period></xbrli:context>
<xbrli:unit id="usd"><xbrli:measure>iso4217:USD</xbrli:measure></xbrli:unit>
<xbrli:unit id="pure"><xbrli:measure>xbrli:pure</xbrli:measure></xbrli:unit>"""


def inline(facts: str, declarations: str = "") -> dict[str, dict]:
    """The rows read from an Inline XBRL document holding these facts, by element id."""
    html = f"""<html xmlns="http://www.w3.org/1999/xhtml" xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"
xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:ixt-sec="http://www.sec.gov/inlineXBRL/transformation/2015-08-31" {declarations}>
<body><ix:header><ix:resources>{RESOURCES}</ix:resources></ix:header><p>{facts}</p></body></html>"""
    return {row["source_element_id"]: row for row in parse_inline_xbrl(html, {"source_sha256": "0" * 64})}


def figure(element_id: str, text: str = "", attributes: str = "") -> str:
    """A numeric fact of a concept of its own, so that no two figures of a document are duplicates of each other."""
    return (f'<ix:nonFraction name="us-gaap:Amount{element_id.title().replace("-", "")}" contextRef="c-1" unitRef="usd" '
            f'decimals="0" id="{element_id}" {attributes}>{text}</ix:nonFraction>')


def words(element_id: str, text: str, attributes: str = 'scale="0"') -> str:
    return figure(element_id, text, f'format="ixt-sec:numwordsen" {attributes}')


class NilByNamespace(unittest.TestCase):
    def test_a_nil_attribute_under_another_prefix_bound_to_the_instance_namespace_is_nil(self):
        rows = inline(figure("f-1", "", 'xs:nil="true"')
                      + '<ix:nonNumeric name="us-gaap:DebtInstrumentDescription" contextRef="c-1" id="f-2" xs:nil="true"></ix:nonNumeric>'
                      + figure("f-3", "12"), f'xmlns:xs="{XSI}"')
        for element_id in ("f-1", "f-2"):
            row = rows[element_id]
            self.assertEqual((row["xsi_nil"], row["transformation_status"], row["value_type"], row["normalized_value"], row["status"]),
                             (True, "nil", "nil", "", "DIRECT"))
        self.assertEqual((rows["f-3"]["xsi_nil"], rows["f-3"]["normalized_value"]), (False, Decimal(12)))

    def test_the_prefix_may_be_declared_on_the_fact_itself(self):
        rows = inline(figure("f-1", "", f'xmlns:n="{XSI}" n:nil="true"'))
        self.assertEqual((rows["f-1"]["xsi_nil"], rows["f-1"]["transformation_status"]), (True, "nil"))

    def test_the_usual_prefix_is_still_nil_bound_or_unbound(self):
        for declarations in (f'xmlns:xsi="{XSI}"', ""):
            rows = inline(figure("f-1", "", 'xsi:nil="true"') + figure("f-2", "", 'xsi:nil="false"'), declarations)
            self.assertEqual((rows["f-1"]["xsi_nil"], rows["f-2"]["xsi_nil"]), (True, False), declarations)

    def test_a_nil_attribute_in_another_namespace_is_not_nil(self):
        for prefix, namespace in (("xs", XSD), ("foo", "http://example.com/foo"), ("xsi", XSD)):
            rows = inline(figure("f-1", "", f'{prefix}:nil="true"'), f'xmlns:{prefix}="{namespace}"')
            self.assertEqual((rows["f-1"]["xsi_nil"], rows["f-1"]["transformation_status"]), (False, "no_format"), prefix)

    def test_a_prefix_nothing_binds_is_not_nil_unless_it_is_the_usual_one(self):
        rows = inline(figure("f-1", "", 'xs:nil="true"'))
        self.assertIs(rows["f-1"]["xsi_nil"], False)

    def test_an_instance_document_resolves_the_namespace_too(self):
        xml = f"""<xbrli:xbrl xmlns:xbrli="http://www.xbrl.org/2003/instance" xmlns:iso4217="http://www.xbrl.org/2003/iso4217"
xmlns:us-gaap="http://fasb.org/us-gaap/2025" xmlns:xs="{XSI}">{RESOURCES}
<us-gaap:DebtInstrumentCarryingAmount contextRef="c-1" unitRef="usd" id="f-1" xs:nil="true"/>
<us-gaap:DebtInstrumentCarryingAmount contextRef="c-1" unitRef="usd" decimals="0" id="f-2">12</us-gaap:DebtInstrumentCarryingAmount>
</xbrli:xbrl>"""
        rows = {row["source_element_id"]: row for row in parse_xbrl_instance(xml, {"source_sha256": "0" * 64})}
        self.assertEqual((rows["f-1"]["xsi_nil"], rows["f-1"]["transformation_status"], rows["f-1"]["value_type"]), (True, "nil", "nil"))
        self.assertIs(rows["f-2"]["xsi_nil"], False)


class NumbersInWords(unittest.TestCase):
    FORMAT = "ixt-sec:numwordsen"

    def test_no_none_nil_and_zero_are_zero(self):
        for text in ("no", "No", "none", "None", "nil", "zero", " no\n"):
            self.assertEqual(apply_transform(text, self.FORMAT), (Decimal(0), "applied"), text)

    def test_a_number_in_words_is_its_integer(self):
        cases = {"one": 1, "two": 2, "Three": 3, "eight": 8, "eleven": 11, "nineteen": 19, "forty": 40, "Sixty-four": 64,
                 "sixty four": 64, "ninety–nine": 99, "five million": 5_000_000, "one hundred and one": 101,
                 "nineteen hundred": 1900, "two thousand, three hundred and forty-five": 2345, "one thousand and one": 1001,
                 "Three Hundred Thousand": 300_000, "one billion, two million three thousand four": 1_002_003_004,
                 "nine quintillion": 9 * 10 ** 18}
        for text, value in cases.items():
            self.assertEqual(apply_transform(text, self.FORMAT), (Decimal(value), "applied"), text)

    def test_a_spelling_the_registry_does_not_have_stays_unsupported(self):
        for text in ("", " ", "NO", "TWO", "tWo", "3", "1,000", "a dozen", "one one", "twenty twenty", "twenty-ten", "million",
                     "hundred", "twenty hundred", "one hundred and", "one million one billion", "minus one", "two and a half",
                     "first", "one sextillion", "no one", "zero one", "—"):
            self.assertEqual(apply_transform(text, self.FORMAT), (None, "unsupported_format"), repr(text))

    def test_the_reader_applies_scale_and_sign_to_the_figure(self):
        rows = inline(words("f-1", "no", "") + words("f-2", "two", 'scale="-2"') + words("f-3", "five million")
                      + words("f-4", "Sixty-four") + words("f-5", "three", 'sign="-"'))
        read = {i: (row["transformation_status"], row["display_value"], row["normalized_value"], row["candidate_value"],
                    row["confidence"], row["status"]) for i, row in rows.items()}
        self.assertEqual(read, {"f-1": ("applied", Decimal(0), Decimal(0), "", "high", "DERIVED_SAFE"),
                                "f-2": ("applied", Decimal(2), Decimal("0.02"), "", "high", "DERIVED_SAFE"),
                                "f-3": ("applied", Decimal(5_000_000), Decimal(5_000_000), "", "high", "DERIVED_SAFE"),
                                "f-4": ("applied", Decimal(64), Decimal(64), "", "high", "DERIVED_SAFE"),
                                "f-5": ("applied", Decimal(-3), Decimal(-3), "", "high", "DERIVED_SAFE")})

    def test_the_reader_gives_an_unsupported_spelling_no_value(self):
        rows = inline(words("f-1", "3") + words("f-2", "several"))
        read = {i: (row["transformation_status"], row["display_value"], row["normalized_value"], row["candidate_value"],
                    row["confidence"], row["status"]) for i, row in rows.items()}
        self.assertEqual(read, {"f-1": ("unsupported_format", "", "", Decimal(3), "low", "UNRESOLVED"),
                                "f-2": ("unsupported_format", "", "", "", "low", "UNRESOLVED")})


if __name__ == "__main__":
    unittest.main()
