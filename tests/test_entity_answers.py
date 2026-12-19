"""Naming answers the filings contradict are replaced, and the rest stand."""

import unittest

from linkgraph.store.entity_answers import DROPPED, SELF, SIBLING, checked

NONE = {"kind": "unnamed", "entity": ""}


def firm(name, kind="company"):
    return {"kind": kind, "entity": name}


def run(*filings, issuer="FORMFACTOR INC"):
    """`filings` in filing order, each a list of (written name, role, answer)."""
    slots, answers, accepted = {}, {}, {}
    for number, uses in enumerate(filings):
        slot = f"filer_{number}"
        slots[slot] = {"links": [{"counterparty": name, "role": role, "issuer": issuer} for name, role, _ in uses]}
        answers[slot] = {str(at): answer for at, (_, _, answer) in enumerate(uses) if answer is not None}
        accepted[slot] = f"20{number + 10}-02-20T21:00:00.000Z"
    out, counts = checked(slots, answers, accepted)
    return [[out[slot][at]["entity"] for at in out[slot]] for slot in out], counts


class CheckedTest(unittest.TestCase):
    def test_a_filer_is_never_its_own_competitor(self):
        given, counts = run([("Synergie CAD", "competitor", firm("FormFactor, Inc.", "product")),
                             ("the Company", "supplier", firm("FormFactor, Inc."))])
        self.assertEqual(given, [["Synergie CAD", "FormFactor, Inc."]])
        self.assertEqual(counts, {SELF: 1})

    def test_a_firm_is_not_merged_into_a_sibling_the_filing_also_names(self):
        given, counts = run([("Flash Ventures", "supplier", firm("Flash Alliance, Ltd.")),
                             ("Flash Alliance Ltd.", "partner", firm("Flash Alliance, Ltd."))])
        self.assertEqual(given, [["Flash Ventures", "Flash Alliance, Ltd."]])
        self.assertEqual(counts, {SIBLING: 1})

    def test_other_spellings_of_a_firm_stay_joined(self):
        for written, full in (("Silicon Labs", "Silicon Laboratories, Inc."), ("Foxconn", "Hon Hai Precision Industry Co., Ltd."),
                              ("Northern Bank and Trust Company", "Northern Bank & Trust Company"),
                              ("Northern Bank & Trust Company", "Northern Bank and Trust Company"),
                              ("Ford affiliates", "Ford Motor Company"), ("Cisco", "Cisco Systems, Inc.")):
            given, counts = run([(written, "customer", firm(full)), (full, "customer", firm(full))])
            self.assertEqual((given, dict(counts)), ([[full, full]], {}), written)

    def test_a_name_most_answers_read_as_a_firm_keeps_it(self):
        epson = ("Epson", "customer", firm("Seiko Epson Corporation"))
        given, counts = run([epson, epson], [("Epson", "customer", NONE)])
        self.assertEqual(given[1], ["Seiko Epson Corporation"])
        self.assertEqual(counts, {DROPPED: 1})

    def test_a_name_never_takes_its_firm_from_a_later_filing(self):
        epson = ("Epson", "customer", firm("Seiko Epson Corporation"))
        self.assertEqual(run([("Epson", "customer", NONE)], [epson, epson])[0][0], ["Epson"])

    def test_an_unnamed_firm_stays_out(self):
        """No answer reads these as a firm, or only half do, or the name has no words of its own."""
        bank = ("Company A", "supplier", firm("First Bank"))
        for uses in ([("certain OEMs", "customer", NONE)], [("Korean bank", "supplier", NONE)] * 2,
                     [("Compute", "customer", firm("Compute Corp.")), ("Compute", "customer", NONE)],
                     [bank, bank, ("Company B", "supplier", NONE)]):
            self.assertEqual(run(uses)[0][0][-1], "")


if __name__ == "__main__":
    unittest.main()
