"""Succession chains from saved SEC histories, the judgement for ambiguous ones, and the business groups. Offline."""

import contextlib
import io
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest import mock

from linkgraph.annotation import relations_sheet, successions
from linkgraph.annotation.successions import RECORDED, STRUCTURE, Succession, business_groups, derive
from linkgraph.llm.judge import Asked

TODAY = {"avago": "broadcom", "broadcom_ltd": "broadcom", "marvell_group": "marvell"}
AVAGO, BROADCOM_LTD, BROADCOM, BROADCOM_CORP = "0001441634", "0001649338", "0001730168", "0001054374"
MARVELL_GROUP, MARVELL, SEAGATE, ASE, MICROSEMI = "0001058057", "0001835632", "0001137789", "0001122411", "0000310568"
KEYS = {AVAGO: "avago", BROADCOM_LTD: "broadcom_ltd", BROADCOM: "broadcom", BROADCOM_CORP: "broadcom_corp",
        MARVELL_GROUP: "marvell_group", MARVELL: "marvell", MICROSEMI: "microsemi"}


def history(cik, name, *filings):
    forms, dates = [f[0] for f in filings], [f[1] for f in filings]
    return {"cik": cik, "name": name, "filings": {"recent": {
        "form": forms, "filingDate": dates, "accessionNumber": [f"{cik}-{i}" for i in range(len(filings))],
        "primaryDocument": [f"doc{i}.htm" for i in range(len(filings))]}}}


# The saved histories' own succession and deregistration filings around each event, with the two that a loose rule would
# wrongly pair: Seagate's 15-12B 29 days after Marvell's 8-K12B (and on its own 8-K12B's day), Microsemi's 39 days after ASE's.
HISTORIES = [
    history(AVAGO, "Avago Technologies LTD", ("10-K", "2015-12-17"), ("15-12B", "2016-02-08")),
    history(BROADCOM_CORP, "BROADCOM CORP", ("15-12G", "2016-02-11"), ("S-4", "2017-12-21")),
    history(BROADCOM_LTD, "Broadcom Pte. Ltd.", ("8-K12B", "2016-02-02"), ("8-K12B/A", "2016-03-02"), ("15-12B", "2018-04-16")),
    history(BROADCOM, "Broadcom Inc.", ("8-K12B", "2018-04-04"), ("15-12B", "2022-01-03")),
    history(MARVELL_GROUP, "MARVELL TECHNOLOGY GROUP LTD", ("15-12G", "2021-04-21")),
    history(MARVELL, "Marvell Technology, Inc.", ("8-K12B", "2021-04-20")),
    history(SEAGATE, "Seagate Technology Holdings plc", ("8-K12B", "2021-05-19"), ("15-12B", "2021-05-19")),
    history(ASE, "ASE Technology Holding Co., Ltd.", ("8-K12B", "2018-04-30")),
    history(MICROSEMI, "MICROSEMI CORP", ("15-12G", "2018-06-08")),
]
FIRST = f"{BROADCOM_LTD}-0"
AVAGO_RECORD = Succession(BROADCOM_LTD, "Broadcom Pte. Ltd.", AVAGO, "Avago Technologies LTD", "8-K12B", FIRST, "2016-02-02",
                          RECORDED, "15-12B 2016-02-08")


def answer(*named):
    return {"predecessors": [{"name": name, "quote": "successor issuer", **({"cik": cik} if cik else {})} for name, cik in named]}


class PairingTest(unittest.TestCase):
    def test_one_deregistration_in_the_window_is_a_succession_by_structure(self):
        derived = derive(HISTORIES)
        self.assertEqual({(s.predecessor_cik, s.successor_cik, s.basis) for s in derived.successions},
                         {(BROADCOM_LTD, BROADCOM, STRUCTURE), (MARVELL_GROUP, MARVELL, STRUCTURE)})
        self.assertEqual(business_groups(derived.successions, KEYS), {"broadcom_ltd": "broadcom", "marvell_group": "marvell"})

    def test_two_deregistrations_leave_the_filing_to_the_judgement(self):
        (ambiguous,) = derive(HISTORIES).ambiguous
        self.assertEqual(ambiguous["accession"], FIRST)
        self.assertEqual([c["cik"] for c in ambiguous["candidates"]], [AVAGO, BROADCOM_CORP])

    def test_the_judgement_names_the_predecessor_among_the_candidates(self):
        by_name = derive(HISTORIES, {FIRST: answer(("Avago Technologies Limited", None))})
        by_cik = derive(HISTORIES, {FIRST: answer(("Avago Technologies Limited", "1441634"))})
        for derived in (by_name, by_cik):
            self.assertEqual(business_groups(derived.successions, KEYS), TODAY)
            self.assertEqual(derived.ambiguous, [])

    def test_a_filing_naming_two_predecessors_joins_both(self):
        derived = derive(HISTORIES, {FIRST: answer(("Avago Technologies LTD", None), ("Broadcom Corp", None))})
        self.assertEqual(business_groups(derived.successions, KEYS), {**TODAY, "broadcom_corp": "broadcom"})

    def test_a_name_that_fits_two_candidates_chooses_neither(self):
        histories = [*HISTORIES, history("0000000099", "BROADCOM LTD", ("15-12B", "2016-02-05"))]
        derived = derive(histories, {FIRST: answer(("Broadcom Limited", None))})
        self.assertEqual(len(derived.ambiguous), 1)
        self.assertNotIn(FIRST, {s.accession for s in derived.successions})

    def test_a_recorded_entry_stands_until_an_answer_decides(self):
        recorded = derive(HISTORIES, recorded=[AVAGO_RECORD])
        self.assertEqual(business_groups(recorded.successions, KEYS), TODAY)
        self.assertEqual(len(recorded.ambiguous), 1)
        answered = derive(HISTORIES, {FIRST: answer(("BROADCOM CORP", None))}, [AVAGO_RECORD])
        self.assertEqual(business_groups(answered.successions, KEYS)["broadcom_corp"], "broadcom")
        self.assertNotIn("avago", business_groups(answered.successions, KEYS))

    def test_a_registrant_with_two_successors_is_refused(self):
        twice = [Succession(BROADCOM, "", AVAGO, "", "8-K12B", "a", "2016-01-01", STRUCTURE),
                 Succession(MARVELL, "", AVAGO, "", "8-K12B", "b", "2016-01-01", STRUCTURE)]
        with self.assertRaises(successions.LinkgraphError):
            business_groups(twice, KEYS)


class JudgementTest(unittest.TestCase):
    def test_the_cover_is_fetched_through_the_sec_transport(self):
        page = b"<html><style>p{}</style><p>Broadcom&nbsp;Limited is the <b>successor issuer</b> to Avago</p></html>"
        with mock.patch.object(successions.transport, "http_get", return_value=page) as get:
            text = successions.fetch_cover({"successor_cik": BROADCOM_LTD, "accession": "0001193125-16-446865",
                                            "primary_document": "d47106d8k12b.htm"})
        get.assert_called_once_with("https://www.sec.gov/Archives/edgar/data/1649338/000119312516446865/d47106d8k12b.htm")
        self.assertEqual(text, "Broadcom Limited is the successor issuer to Avago")

    def test_answers_come_back_by_accession(self):
        ambiguous = derive(HISTORIES).ambiguous
        reply = answer(("Avago Technologies LTD", None))
        answers = successions.ask_ambiguous(ambiguous, lambda texts: Asked({texts[0]: reply}),
                                            cover=lambda entry: f"cover of {entry['accession']}")
        self.assertEqual(answers, {FIRST: reply})
        self.assertEqual(successions.ask_ambiguous(ambiguous, lambda texts: Asked({texts[0]: None}), cover=lambda e: "x"), {})

    def test_the_question_is_versioned_by_its_wording(self):
        self.assertTrue(successions.PREDECESSOR.version.startswith("succession-"))


class CommandTest(unittest.TestCase):
    def test_an_offline_run_keeps_the_recorded_chain_and_lists_the_filing_still_to_judge(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "subs").mkdir()
            for h in HISTORIES:
                (root / "subs" / f"CIK{h['cik']}.json").write_text(json.dumps(h), encoding="utf-8")
            out = root / "successions.json"
            out.write_text(json.dumps({"successions": [asdict(AVAGO_RECORD)]}), encoding="utf-8")
            with mock.patch.object(successions, "anchor_keys", return_value=KEYS), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(successions.main(["--submissions", str(root / "subs"), "--out", str(out)]), 0)
            written = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(written["business"], TODAY)
        self.assertEqual([a["accession"] for a in written["ambiguous"]], [FIRST])
        self.assertEqual(written["question"], successions.PREDECESSOR.version)


class GeneratedFileTest(unittest.TestCase):
    def test_the_generated_groups_are_todays_three(self):
        document = successions.load()
        self.assertEqual(document["business"], TODAY)
        entries = [Succession(**e) for e in document["successions"]]
        self.assertEqual(business_groups(entries, successions.anchor_keys()), TODAY)
        self.assertEqual({e.basis for e in entries}, {STRUCTURE, RECORDED})
        self.assertEqual([e.predecessor_cik for e in entries if e.basis == RECORDED], [AVAGO])

    def test_relations_sheet_reads_them(self):
        self.assertEqual({key: relations_sheet.business(key) for key in TODAY}, TODAY)
        self.assertEqual(relations_sheet.business("broadcom_corp"), "broadcom_corp")


if __name__ == "__main__":
    unittest.main()
