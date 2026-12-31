"""Naming answers the filings contradict are replaced, and the rest stand."""

import unittest

from linkgraph.store.entity_answers import APART, DEFINED, DROPPED, FAMILY, JOINED, KNOWN, OWNED, PROPER, RENAMED, SELF, SHORT, SIBLING, SLIP, USUAL, checked

NONE = {"kind": "unnamed", "entity": ""}
NOT_A_BUSINESS = {"kind": "not_a_business", "entity": ""}
SEVERAL = {"kind": "several", "entity": ""}


def firm(name, kind="company"):
    return {"kind": kind, "entity": name}


def run(*filings, issuer="FORMFACTOR INC", shared=frozenset(), quote="a company that sells compute to OEMs and a bank",
        definitions=None):
    """`filings` in filing order, each a list of (written name, role, answer)."""
    slots, answers, accepted = {}, {}, {}
    for number, uses in enumerate(filings):
        slot = f"filer_{number}"
        slots[slot] = {"links": [{"counterparty": name, "role": role, "issuer": issuer, "quote": quote} for name, role, _ in uses]}
        answers[slot] = {str(at): answer for at, (_, _, answer) in enumerate(uses) if answer is not None}
        accepted[slot] = f"20{number + 10}-02-20T21:00:00.000Z"
    out, counts = checked(slots, answers, accepted, shared, definitions)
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

    def test_a_short_form_keeps_the_meaning_the_filers_earlier_filing_gave_it(self):
        given, counts = run([('Taiwan Sumida Electronics, Inc. ("TSE")', "customer", firm("Taiwan Sumida Electronics, Inc."))],
                            [("TSE", "customer", firm("Taiwan Semiconductor Engineering, Inc."))])
        self.assertEqual(given[1], ["Taiwan Sumida Electronics, Inc."])
        self.assertEqual(counts, {DEFINED: 1})

    def test_a_short_form_an_earlier_filing_read_as_the_filer_keeps_its_own_firm(self):
        given, _ = run([('FormFactor ABC Mask Corporation ("FAMC")', "subsidiary", firm("FormFactor, Inc."))],
                       [("FAMC", "partner", firm("FormFactor ABC Mask Corporation"))])
        self.assertEqual(given[1], ["FormFactor ABC Mask Corporation"])

    def test_initials_that_skip_a_word_beside_the_firms_own_name_are_another_firm(self):
        uses = [("Murata", "customer", firm("Murata Manufacturing Co., Ltd.")), ("MTC", "customer", firm("Murata Manufacturing Co., Ltd."))]
        self.assertEqual(run(uses, quote="Murata and MTC represented 13% and 12%")[0], [["Murata Manufacturing Co., Ltd.", "MTC"]])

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

    def test_a_group_whose_firms_the_filer_names_keeps_its_name(self):
        firms = [("Weikeng Industrial Co. Ltd.", "customer", firm("Weikeng Industrial Co., Ltd.")),
                 ("Weikeng International Co. Ltd.", "customer", firm("Weikeng International Co., Ltd."))]
        group = [("Weikeng Group", "customer", SEVERAL)]
        given, counts = run(firms, group)
        self.assertEqual(given[1], ["Weikeng Group"])
        self.assertEqual(counts, {FAMILY: 1})
        self.assertEqual(run(group, firms)[0][0], [""], "only a later filing names its firms")
        self.assertEqual(run(firms[:1], group)[0][1], [""], "one firm is no group")
        self.assertEqual(run(firms, group, shared={"weikeng"})[0][1], [""], "a common first word shows no group")

    def test_the_short_form_of_a_group_is_the_group(self):
        firms = [("Weikeng Industrial Co. Ltd.", "customer", firm("Weikeng Industrial Co., Ltd.")),
                 ("Weikeng International Co. Ltd.", "customer", firm("Weikeng International Co., Ltd."))]
        short = ("Weikeng", "customer", firm("Weikeng Electronics Co., Ltd."))
        group = ("Weikeng Group", "customer", SEVERAL)
        given, counts = run(firms, [short, group])
        self.assertEqual(given[1], ["Weikeng Group", "Weikeng Group"])
        self.assertEqual(counts, {FAMILY: 1, SHORT: 1})
        self.assertEqual(run(firms, [short])[0][1], ["Weikeng Electronics Co., Ltd."], "the filing names no group")

    def test_a_short_form_keeps_a_firm_the_filing_names_or_one_renamed(self):
        parties = [("IBM Credit LLC", "partner", firm("IBM Credit LLC")), ("IBM Factoring", "partner", firm("IBM Factoring")),
                   ("IBM Parties", "partner", SEVERAL)]
        for full in ("IBM Credit LLC", "International Business Machines Corporation"):
            self.assertEqual(run([*parties, ("IBM", "customer", firm(full))])[0][0][2:], ["IBM Parties", full])

    def test_a_short_form_is_the_one_firm_the_filings_name_by_it(self):
        delta = [("Delta Electronics", "customer", firm("Delta Electronics, Inc."))]
        rtm = [("Real Time Metrology Inc. (“RTM”)", "supplier", firm("Real Time Metrology, Inc."))]
        for longer, short in ((delta, "Delta"), (rtm, "RTM")):
            full = longer[0][2]["entity"]
            given, counts = run(longer, [(short, "customer", NONE)])
            self.assertEqual((given[1], dict(counts)), ([full], {KNOWN: 1}))
            self.assertEqual(run([(short, "customer", NONE)], longer)[0][0], [short], "only a later filing names the firm")
        other = [("Delta Networks", "customer", firm("Delta Networks, Inc."))]
        self.assertEqual(run(delta, other, [("Delta", "customer", NONE)])[0][2], ["Delta"], "two firms begin with the word")

    def test_a_description_is_no_short_form(self):
        longer = [("Taiwan Bank Corporation", "supplier", firm("Taiwan Bank Corporation")),
                  ("Customer Service Inc.", "supplier", firm("Customer Service Inc."))]
        for name in ("Taiwan", "Customer A"):
            self.assertEqual(run(longer, [(name, "supplier", NONE)], shared={"taiwan"})[0][1], [""], name)

    def test_a_name_in_words_used_for_nothing_else_keeps_its_name(self):
        given, counts = run([("Luxsan", "customer", NONE)])
        self.assertEqual((given, dict(counts)), ([["Luxsan"]], {PROPER: 1}))
        for label in ("Bank", "Belgian Bank", "OEM", "Buyer B", "a Luxsan affiliate"):
            self.assertEqual(run([(label, "customer", NONE)])[0], [[""]], label)
        lexmark = ("Lexmark", "customer", firm("Lexmark International, Inc."))
        self.assertEqual(run([lexmark], [("Lexmark", "customer", NONE)])[0][1], ["Lexmark International, Inc."])

    def test_one_use_read_as_no_business_against_all_others_is_a_slip(self):
        hp = ("Hewlett-Packard Company", "customer", firm("Hewlett-Packard Company"))
        slip = ("Hewlett-Packard Company (“HP”)", "partner", NOT_A_BUSINESS)
        given, counts = run([hp, hp], [slip])
        self.assertEqual((given[1], dict(counts)), (["Hewlett-Packard Company"], {SLIP: 1}))
        self.assertEqual(run([hp, hp], [slip, slip])[0][1], ["", ""], "more than one use is read so")
        foundation = ("Hewlett-Packard Foundation", "partner", NOT_A_BUSINESS)
        self.assertEqual(run([hp, hp], [foundation])[0][1], [""], "another name")

    def test_an_abbreviated_name_is_the_one_firm_it_shortens(self):
        full = "Fairchild Semiconductor International, Inc."
        fairchild, short = [(full, "competitor", firm(full))], [("Fairchild Semiconductor Intl., Inc.", "customer", NONE)]
        given, counts = run(fairchild, short)
        self.assertEqual((given[1], dict(counts)), ([full], {KNOWN: 1}))
        self.assertEqual(run(short, fairchild)[0][0], ["Fairchild Semiconductor Intl., Inc."], "only a later filing names it")
        analytics = [("Customer Analytics", "supplier", firm("Customer Analytics"))]
        self.assertEqual(run(analytics, [("Customer A", "customer", NONE)])[0][1], [""])

    def test_a_subsidiary_keeps_its_other_roles(self):
        owned, partner = ("MMJ Companies", "subsidiary", None), ("MMJ Companies", "partner", SEVERAL)
        given, counts = run([owned, partner])
        self.assertEqual((given, dict(counts)), ([["MMJ Companies"]], {OWNED: 1}))
        self.assertEqual(run([partner], [owned])[0][0], [""], "only a later filing names the subsidiary")
        self.assertEqual(run([("MMJ", "subsidiary", None), ("MMJ suppliers", "supplier", SEVERAL)])[0], [[""]])

    def test_a_firm_the_filer_renamed_after_itself_is_not_the_filer(self):
        bought = ("Quantum Research Group Ltd.", "supplier", firm("Quantum Research Group Ltd."))
        renamed = ("Quantum Research Group Ltd. (now known as FormFactor Ireland Limited)", "supplier",
                   firm("FormFactor Ireland Limited"))
        given, counts = run([bought], [bought], [renamed])
        self.assertEqual((given[2], dict(counts)), (["Quantum Research Group Ltd."], {RENAMED: 1}))
        self.assertEqual(run([renamed], [bought], [bought])[0][0], ["FormFactor Ireland Limited"], "only later filings")
        brand = (*renamed[:2], firm("FormFactor Ireland Limited", "product"))
        self.assertEqual(run([bought], [bought], [brand])[1], {}, "the filer's own brand")
        filer = ("the Company", "supplier", firm("FormFactor, Inc."))
        self.assertEqual(run([filer], [filer])[1], {})

    def test_joined_names_are_the_one_firm_the_filings_know(self):
        grace = [("Grace", "supplier", firm("Grace Semiconductor Manufacturing Corporation"))]
        both = [("GRACE/HHNEC", "supplier", SEVERAL)]
        given, counts = run(grace, both)
        self.assertEqual((given[1], dict(counts)), (["Grace Semiconductor Manufacturing Corporation"], {JOINED: 1}))
        self.assertEqual(run(both, grace)[0][0], [""], "only a later filing names the firm")
        self.assertEqual(run(grace, both, shared={"grace"})[0][1], [""], "a common first word names no one firm")
        hhnec = [("HHNEC", "supplier", firm("Shanghai Hua Hong NEC Electronics Company, Limited"))]
        self.assertEqual(run([*grace, *hhnec], both)[0][1], [""], "one link cannot stand for two firms")
        self.assertEqual(run(grace, [("CEMs/ODMs", "customer", SEVERAL)])[0][1], [""])

    def test_a_list_of_firms_is_not_a_group(self):
        firms = [("Intel Corporation", "customer", firm("Intel Corporation")),
                 ("Intel Capital", "partner", firm("Intel Capital Corporation"))]
        for name in ("Intel and AMD", "Intel’s suppliers", "OEMs"):
            self.assertEqual(run([*firms, (name, "customer", SEVERAL)])[0][0][-1], "", name)

    def test_a_name_listed_beside_the_firms_own_short_form_is_another_firm(self):
        huali = firm("Shanghai Huali Microelectronics Corporation")
        given, counts = run([("HLMC", "supplier", huali), ("HH-Grace", "supplier", huali)], quote="UMC, HLMC and HH-Grace")
        self.assertEqual((given, counts), ([[huali["entity"], "HH-Grace"]], {APART: 1}))

    def test_a_repeated_short_form_takes_the_firm_other_filers_mean(self):
        amd = "Advanced Micro Devices, Inc."
        slots = {f"{name}_{year}": {"links": [{"counterparty": "AMD", "role": "competitor", "issuer": name, "quote": "AMD"}]}
                 for name, year in (("Intel", 2012), ("NVIDIA", 2013), ("Xilinx", 2014), ("Marvell", 2023))}
        answers = {slot: {"0": firm("AMD" if slot == "Marvell_2023" else amd)} for slot in slots}
        out, counts = checked(slots, answers, {slot: f"{slot[-4:]}-02-20T21:00:00.000Z" for slot in slots})
        self.assertEqual((out["Marvell_2023"]["0"]["entity"], counts), (amd, {USUAL: 1}))

    def test_a_short_form_means_the_firm_its_own_filing_defines_it_for(self):
        tsmc = firm("Taiwan Semiconductor Manufacturing Company Limited")
        given, counts = run([("TSI", "supplier", tsmc), ("Tejas Silicon, Inc.", "partner", firm("Tejas Silicon, Inc."))],
                            definitions=lambda slot: {("tsi",): {"Tejas Silicon, Inc."}})
        self.assertEqual((given, counts), ([["Tejas Silicon, Inc."] * 2], {DEFINED: 1}))


if __name__ == "__main__":
    unittest.main()
