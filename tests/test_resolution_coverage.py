import contextlib
import csv
import io
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

from linkgraph.annotation import resolve_semis

CORPUS = "0000000100"


def mention(name: str, first: str) -> dict:
    return {"variants": Counter({name: 1}), "roles": {"customer"}, "first_filing": first}


def history(name: str, former: list | None = None, filings: list | None = None, files: list | None = None) -> dict:
    """A saved submission history; `filings` holds (form, filing date) pairs."""
    filings = filings or []
    return {"name": name, "formerNames": former or [],
            "filings": {"recent": {"form": [f for f, _ in filings], "filingDate": [d for _, d in filings]},
                        "files": [{"filingFrom": d} for d in files or []]}}


class Fixture(unittest.TestCase):
    """SEC's name lists, today's tickers, the corpus manifest and saved histories, written to a temporary directory."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.names = self.root / "names"
        (self.names / "submissions").mkdir(parents=True)
        (self.root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": {"s": {"cik": CORPUS}}}))
        for target, value in (("ROOT", self.root), ("NAMES", self.names)):
            patcher = mock.patch.object(resolve_semis, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def sec(self, lookup: list[tuple[str, str]], listed: list[str] = ()) -> None:
        lines = [f"CORPUS CO:{CORPUS}:", *(f"{name}:{cik}:" for name, cik in lookup)]
        (self.names / "cik-lookup-data.txt").write_text("\n".join(lines) + "\n", encoding="latin-1")
        tickers = {str(i): {"cik_str": int(cik), "ticker": f"T{i}", "title": ""} for i, cik in enumerate(listed)}
        (self.names / "company_tickers.json").write_text(json.dumps(tickers))

    def save(self, cik: str, sub: dict) -> None:
        (self.names / "submissions" / f"CIK{cik}.json").write_text(json.dumps(sub))

    def resolved(self, found: dict, past: bool = False) -> dict[str, tuple[str, str]]:
        pool = resolve_semis._pool()
        others = resolve_semis.past_registrants(pool) if past else set()
        rows = resolve_semis.resolve(found, resolve_semis._candidate_names(others), others, resolve_semis._listed())
        return {r["mention"]: (r["cik"], r["basis"]) for r in rows}


class SecNameFormsTest(Fixture):
    def test_state_suffix_and_incorporated_meet(self):
        self.sec([("QUALCOMM INC/DE", "0000804328"), ("DIODES INC /DEL/", "0000029002"), ("ITRON INC /WA/", "0000780571")],
                 listed=["0000804328", "0000029002", "0000780571"])
        rows = self.resolved({("qualcomm",): mention("Qualcomm", "2014-01-01"),
                              ("qualcomm", "incorporated"): mention("Qualcomm Incorporated", "2014-01-01"),
                              ("diodes", "incorporated"): mention("Diodes Incorporated", "2014-01-01"),
                              ("itron",): mention("Itron", "2014-01-01")})
        self.assertEqual(rows, {"Qualcomm": ("0000804328", "unique name"), "Qualcomm Incorporated": ("0000804328", "unique name"),
                                "Diodes Incorporated": ("0000029002", "unique name"), "Itron": ("0000780571", "unique name")})

    def test_dotted_legal_form_meets_the_plain_one(self):
        self.sec([("NXP SEMICONDUCTORS N.V.", "0001413447")], listed=["0001413447"])
        rows = self.resolved({("nxp", "semiconductors"): mention("NXP Semiconductors NV", "2014-01-01"),
                              ("nxp", "semiconductors", "n", "v"): mention("NXP Semiconductors N.V", "2014-01-01")})
        self.assertEqual(set(rows.values()), {("0001413447", "unique name")})

    def test_an_adr_facility_is_not_the_issuer(self):
        self.sec([("MURATA MANUFACTURING CO., LTD./ADR", "0001450468")], listed=["0001450468"])
        rows = self.resolved({("murata", "manufacturing"): mention("Murata Manufacturing", "2014-01-01")})
        self.assertEqual(rows, {"Murata Manufacturing": ("", "no candidate")})


class NameDatesTest(Fixture):
    def setUp(self):
        super().setUp()
        self.save("0000000002", history("NEW NAME INC", [{"name": "OLD NAME CORP", "from": "2000-01-01", "to": "2015-06-30"}]))

    def test_a_later_name_is_not_matched_before_it_was_taken(self):
        self.assertIs(resolve_semis.name_in_use("0000000002", ("new", "name"), "2014-01-01"), False)
        self.assertIs(resolve_semis.name_in_use("0000000002", ("new", "name"), "2016-01-01"), True)
        rows = resolve_semis.resolve({("new", "name"): mention("New Name", "2014-01-01")}, {("new", "name"): {"0000000002"}})
        self.assertEqual([(r["cik"], r["basis"]) for r in rows], [("", "name not in use on the filing date")])

    def test_an_earlier_name_is_not_matched_after_it_was_dropped(self):
        self.assertIs(resolve_semis.name_in_use("0000000002", ("old", "name"), "2014-01-01"), True)
        self.assertIs(resolve_semis.name_in_use("0000000002", ("old", "name"), "2016-01-01"), False)

    def test_a_suffix_freed_name_still_waits_for_its_own_dates(self):
        # Today's Arm Holdings plc registered in 2023; with "/UK" gone its name would otherwise catch a 2014 "ARM Holdings".
        self.sec([("ARM HOLDINGS PLC /UK", "0001973239"), ("ARM HOLDINGS LTD", "0001973239")], listed=["0001973239"])
        former = [{"name": "Arm Holdings Ltd", "from": "2023-04-28", "to": "2023-09-01"}]
        self.save("0001973239", history("ARM HOLDINGS PLC /UK", former, [("F-1", "2023-04-28"), ("20-F", "2024-05-29")]))
        rows = self.resolved({("arm", "holdings"): mention("ARM Holdings", "2014-02-18")})
        self.assertEqual(rows, {"ARM Holdings": ("", "name not in use on the filing date")})
        rows = self.resolved({("arm", "holdings"): mention("Arm Holdings", "2024-06-01")})
        self.assertEqual(rows, {"Arm Holdings": ("0001973239", "unique name")})

    def test_an_acquired_registrant_is_not_meant_after_its_last_annual_report(self):
        self.sec([("BROADCOM CORP", "0001054374"), ("BROADCOM INC.", "0001730168"), ("BROADCOM LTD", "0001730168")],
                 listed=["0001730168"])
        slots = {"s": {"cik": CORPUS}, "b": {"cik": "0001054374"}}
        (self.root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": slots}))
        # Broadcom Corp., a corpus registrant, kept filing for its debt to 2020, but its last 10-K was January 2015.
        self.save("0001054374", history("BROADCOM CORP", filings=[("10-K", "2015-01-29"), ("8-K", "2020-07-06")]))
        self.save("0001730168", history("Broadcom Inc.", [{"name": "Broadcom Ltd", "from": "2018-02-06", "to": "2018-03-09"}],
                                        [("10-K", "2018-12-21"), ("10-K", "2025-12-18")]))
        rows = self.resolved({("broadcom",): mention("Broadcom", "2019-03-28")})
        self.assertEqual(rows, {"Broadcom": ("0001730168", "unique name")})
        rows = self.resolved({("broadcom",): mention("Broadcom", "2014-02-27")})
        self.assertEqual(rows, {"Broadcom": ("0001054374", "unique name")})

    def test_a_listed_registrant_is_kept_after_it_stopped_reporting(self):
        self.sec([("HITACHI LTD", "0000047710")], listed=["0000047710"])
        self.save("0000047710", history("HITACHI LTD", filings=[("20-F", "2012-06-20")]))
        found = {("hitachi",): mention("Hitachi", "2019-08-20")}
        self.assertEqual(self.resolved(found), {"Hitachi": ("0000047710", "unique name")})
        names = resolve_semis._candidate_names()
        unlisted = resolve_semis.resolve(found, names)
        self.assertEqual([(r["cik"], r["basis"]) for r in unlisted], [("", "name not in use on the filing date")])


class PastRegistrantsTest(Fixture):
    def setUp(self):
        super().setUp()
        self.sec([("GOOGLE INC.", "0001288776"), ("GOOGLE LLC", "0001288776"), ("ARROW, LLC", "0001649633")])
        self.save("0001288776", history("Google LLC", [{"name": "GOOGLE INC.", "from": "2004-04-29", "to": "2017-09-01"}],
                                        [("10-K", "2005-03-30"), ("10-K", "2015-02-06"), ("8-K", "2019-01-02")], ["2004-04-29"]))
        self.save("0001649633", history("ARROW, LLC", filings=[("D", "2015-08-01")]))

    def test_a_past_registrant_is_matched_only_on_its_own_dates(self):
        found = {("google",): mention("Google", "2014-11-25")}
        self.assertEqual(self.resolved(found, past=True), {"Google": ("0001288776", "unique name")})
        self.assertEqual(self.resolved({("google",): mention("Google", "2003-01-01")}, past=True),
                         {"Google": ("", "name not in use on the filing date")})
        self.assertEqual(self.resolved({("google",): mention("Google", "2019-01-01")}, past=True),
                         {"Google": ("", "name not in use on the filing date")})

    def test_only_a_reporting_company_becomes_a_past_registrant(self):
        self.assertEqual(resolve_semis.past_registrants(resolve_semis._pool()), {"0001288776"})
        self.assertEqual(self.resolved({("arrow",): mention("Arrow", "2016-01-01")}, past=True), {"Arrow": ("", "no candidate")})

    def test_past_registrants_can_be_excluded(self):
        self.assertEqual(self.resolved({("google",): mention("Google", "2014-11-25")}), {"Google": ("", "no candidate")})

    def test_fetch_saves_the_histories_of_outside_registrants_with_a_mentioned_name(self):
        lookup = (self.names / "cik-lookup-data.txt").read_bytes()
        tickers = (self.names / "company_tickers.json").read_bytes()
        fetched = []

        def http_get(url, use_cache=True):
            fetched.append(url)
            return {resolve_semis.LOOKUP_URL: lookup, resolve_semis.TICKERS_URL: tickers}.get(url, b"{}")
        with mock.patch.object(resolve_semis.transport, "http_get", http_get), \
                mock.patch.object(resolve_semis, "mentions", lambda links_name=None: {("google",): {}, ("acme",): {}}):
            # The fixture has saved this registrant's history already; refresh so the request shows it is wanted.
            self.assertEqual(resolve_semis.fetch(refresh=True), 0)
        self.assertIn(resolve_semis.SUBMISSIONS_URL.format(cik="0001288776"), fetched)
        self.assertNotIn(resolve_semis.SUBMISSIONS_URL.format(cik="0001649633"), fetched)


class AliasTest(Fixture):
    def setUp(self):
        super().setUp()
        self.sec([])
        self.aliases = (resolve_semis.Alias("Marvel", "0000000011", "OLD MARVEL LTD", valid_to="2021-04-19"),
                        resolve_semis.Alias("Marvel", "0000000012", "Marvel, Inc.", valid_from="2021-04-20"))

    def test_no_alias_is_kept_by_hand(self):
        self.assertEqual(resolve_semis.ALIASES, ())

    def test_a_callers_alias_resolves_to_the_registrant_of_its_date(self):
        names = resolve_semis._candidate_names()
        for on, cik in (("2017-12-21", "0000000011"), ("2022-03-01", "0000000012")):
            rows = resolve_semis.resolve({("marvel",): mention("Marvel", on)}, names, aliases=self.aliases)
            self.assertEqual([(r["cik"], r["basis"]) for r in rows], [(cik, "alias")])

    def test_an_alias_against_another_candidate_abstains(self):
        self.sec([("CISCO HOLDINGS INC", "0000000777")], listed=["0000000777"])
        aliases = (resolve_semis.Alias("Cisco Holdings", "0000858877", "CISCO SYSTEMS, INC."),)
        rows = resolve_semis.resolve({("cisco", "holdings"): mention("Cisco Holdings", "2014-01-01")},
                                     resolve_semis._candidate_names(), aliases=aliases)
        self.assertEqual([(r["cik"], r["basis"]) for r in rows], [("", "several candidates")])


CISCO, CISCO_HOLDINGS = "0000858877", "0000000777"


class UniquePrefixTest(Fixture):
    def test_the_one_registrant_whose_dated_name_the_mention_begins(self):
        self.sec([("CISCO SYSTEMS, INC.", CISCO)], listed=[CISCO])
        self.save(CISCO, history("CISCO SYSTEMS, INC.", filings=[("10-K", "2014-09-01")]))
        self.assertEqual(self.resolved({("cisco",): mention("Cisco", "2014-11-25")}), {"Cisco": (CISCO, "unique prefix")})

    def test_a_prefix_without_a_saved_history_abstains(self):
        self.sec([("CISCO SYSTEMS, INC.", CISCO)], listed=[CISCO])
        self.assertEqual(self.resolved({("cisco",): mention("Cisco", "2014-11-25")}),
                         {"Cisco": ("", "prefix without a dated name")})

    def test_two_registrants_the_mention_begins_abstain(self):
        self.sec([("CISCO SYSTEMS, INC.", CISCO), ("CISCO HOLDINGS INC", CISCO_HOLDINGS)], listed=[CISCO, CISCO_HOLDINGS])
        self.save(CISCO, history("CISCO SYSTEMS, INC.", filings=[("10-K", "2014-09-01")]))
        # A candidate whose history is not saved still counts against uniqueness.
        self.assertEqual(self.resolved({("cisco",): mention("Cisco", "2014-11-25")}), {"Cisco": ("", "several candidates")})

    def test_a_name_the_mention_once_was_blocks_its_successors_name(self):
        self.sec([("MOTOROLA INC", "0000068505"), ("MOTOROLA SOLUTIONS, INC.", "0000068505")], listed=["0000068505"])
        former = [{"name": "MOTOROLA INC", "from": "1994-01-01", "to": "2011-01-04"}]
        self.save("0000068505", history("Motorola Solutions, Inc.", former, [("10-K", "2019-02-15")]))
        self.assertEqual(self.resolved({("motorola",): mention("Motorola", "2019-11-14")}),
                         {"Motorola": ("", "name not in use on the filing date")})

    def test_words_after_a_legal_form_are_not_the_firms_name(self):
        self.sec([("MURATA MANUFACTURING CO., LTD./ADR", "0001450468")], listed=["0001450468"])
        self.save("0001450468", history("MURATA MANUFACTURING CO., LTD./ADR", filings=[("20-F", "2013-06-01")]))
        rows = self.resolved({("murata",): mention("Murata", "2014-01-01")})
        self.assertEqual(rows, {"Murata": ("", "no candidate")})


TSMC = "0001046179"


class DefinedShortFormTest(Fixture):
    def setUp(self):
        super().setUp()
        self.sec([("TAIWAN SEMICONDUCTOR MANUFACTURING CO LTD", TSMC)], listed=[TSMC])
        document = self.root / "filings" / "x_2014" / "x10k.htm"
        document.parent.mkdir(parents=True)
        document.write_text("<p>We buy wafers from Taiwan Semiconductor Manufacturing Company Limited (TSMC), our main "
                            "foundry, and from <b>Acme Wafers</b> (the &#8220;Foundry&#8221;).</p>", encoding="utf-8")
        slots = {"s": {"cik": CORPUS}, "x_2014": {"cik": CORPUS, "documents": [{"path": "filings/x_2014/x10k.htm"}]}}
        (self.root / resolve_semis.MANIFEST_NAME).write_text(json.dumps({"slots": slots}))

    def rows(self, filings: dict) -> list[tuple[str, str]]:
        entry = {**mention("TSMC", "2014-05-16"), "filings": filings}
        rows = resolve_semis.resolve({("tsmc",): entry}, resolve_semis._candidate_names(),
                                     defined_in=resolve_semis.filing_definitions())
        return [(r["cik"], r["basis"]) for r in rows]

    def test_a_short_form_resolves_through_the_name_its_filing_defines(self):
        self.assertEqual(self.rows({"x_2014": "2014-05-16"}), [(TSMC, "defined short form")])

    def test_another_filings_definition_does_not_count(self):
        self.assertEqual(self.rows({"y_2014": "2014-05-16"}), [("", "no candidate")])


class JudgementFixture(Fixture):
    """A mention whose filing names no registrant by name, with two registrants sharing its first word."""

    def setUp(self):
        super().setUp()
        self.sec([("TOWER SEMICONDUCTOR LTD", "0000928876"), ("TOWER INTERNATIONAL INC", "0000000555")],
                 listed=["0000928876", "0000000555"])
        quote = 'We buy wafers from TowerJazz Texas, Inc. ("TowerJazz"), a subsidiary of Tower Semiconductor Ltd.'
        self.entry = {**mention("TowerJazz", "2019-08-21"), "filings": {"m_2019": "2019-08-21"},
                      "quotes": {"m_2019": {quote}}}
        self.names = resolve_semis._candidate_names()

    def row(self, judged) -> tuple[str, str]:
        (row,) = resolve_semis.resolve({("towerjazz",): self.entry}, self.names, judged=judged)
        return row["cik"], row["basis"]

    def question(self) -> str:
        text, offered = resolve_semis.judgement_of(self.entry, ("towerjazz",), self.names)
        self.assertEqual(offered, {"0000928876", "0000000555"})
        return text


class JudgementTest(JudgementFixture):
    def test_an_unasked_mention_awaits_judgement(self):
        self.assertEqual(self.row({}), ("", "awaiting judgement"))
        self.assertEqual(self.row(None), ("", "no candidate"))

    def test_the_saved_answer_decides(self):
        self.assertEqual(self.row({self.question(): {"cik": "0000928876"}}), ("0000928876", "judgement"))
        self.assertEqual(self.row({self.question(): {"cik": "none"}}), ("", "judged none"))

    def test_an_answer_naming_a_registrant_not_offered_is_no_answer(self):
        self.assertEqual(self.row({self.question(): {"cik": "0000000001"}}), ("", "awaiting judgement"))

    def test_the_question_is_the_same_whatever_the_order(self):
        reordered = {**self.entry, "quotes": {"m_2019": set(reversed(sorted(self.entry["quotes"]["m_2019"])))}}
        self.assertEqual(resolve_semis.judgement_of(reordered, ("towerjazz",), self.names)[0], self.question())


class ScoreTest(Fixture):
    def test_score_resolves_the_judged_rows_again(self):
        self.sec([("QUALCOMM INC/DE", "0000804328"), ("INTEL CORP", "0000050863"), ("GOOGLE INC.", "0001288776")],
                 listed=["0000804328", "0000050863"])
        self.save("0001288776", history("GOOGLE INC.", filings=[("10-K", "2014-02-12")], files=["2004-04-29"]))
        sheet = self.root / "resolution_dev.csv"
        with sheet.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=resolve_semis.COLUMNS)
            writer.writeheader()
            for name, cik, verdict in (("Intel", "0000050863", "right"), ("Qualcomm", "", "should_resolve"),
                                       ("Google", "", "should_abstain")):
                writer.writerow({"mention": name, "mentions": 1, "roles": "customer", "first_filing": "2014-06-01", "cik": cik,
                                 "verdict": verdict})
        outputs = []
        for with_past in (False, True):
            out = io.StringIO()
            with mock.patch.object(resolve_semis, "SHEET", sheet), contextlib.redirect_stdout(out):
                self.assertEqual(resolve_semis.score(with_past), 0)
            outputs.append(out.getvalue())
        self.assertIn("precision 1/1; coverage of resolvable mentions 1/2", outputs[0])
        self.assertIn("1 right, 0 wrong, 1 to judge", outputs[0])
        self.assertIn("coverage 1/2 confirmed, 2/2 if every row to judge is right", outputs[0])
        self.assertIn("with past registrants: 1 right, 1 wrong, 1 to judge", outputs[1])
        self.assertIn("against should_abstain: 'Google'", outputs[1])

    def test_rows_judged_apart_that_now_share_a_key_are_each_scored(self):
        self.sec([("QUALCOMM INC/DE", "0000804328")], listed=["0000804328"])
        sheet = self.root / "resolution_dev.csv"
        with sheet.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=resolve_semis.COLUMNS)
            writer.writeheader()
            for name in ("Qualcomm", "Qualcomm Incorporated"):
                writer.writerow({"mention": name, "mentions": 1, "roles": "customer", "first_filing": "2014-06-01",
                                 "cik": "", "verdict": "should_resolve"})
        out = io.StringIO()
        with mock.patch.object(resolve_semis, "SHEET", sheet), contextlib.redirect_stdout(out):
            self.assertEqual(resolve_semis.score(), 0)
        self.assertIn("0 right, 0 wrong, 2 to judge", out.getvalue())


class RescoredTest(unittest.TestCase):
    def test_verdicts_hold_only_while_the_cik_does(self):
        rows = [{"mention": m, "cik": c, "verdict": v} for m, c, v in (
            ("Intel", "1", "right"), ("SailPoint", "2", "right"), ("ESG", "3", "wrong"), ("Qualcomm", "", "should_resolve"),
            ("Altera", "", "should_abstain"), ("Samsung", "", "should_abstain"), ("Ichor", "", "should_resolve"))]
        resolved = {"Intel": "1", "SailPoint": "", "ESG": "3", "Qualcomm": "4", "Altera": "5", "Samsung": "", "Ichor": ""}
        groups = {group: [r["mention"] for r in members] for group, members in resolve_semis.rescored(rows, resolved).items()}
        self.assertEqual(groups, {"right": ["Intel"], "missed": ["SailPoint", "Ichor"], "wrong": ["ESG", "Altera"],
                                  "to judge": ["Qualcomm"], "abstained": ["Samsung"]})


if __name__ == "__main__":
    unittest.main()
