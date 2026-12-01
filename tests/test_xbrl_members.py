"""XBRL customer members: the label linkbase is fetched and pinned, member names are judged once each, and the links read
only the cached judgements."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import xbrl_members
from linkgraph.core.errors import LinkgraphError
from linkgraph.llm import judge
from linkgraph.llm.model import PROFILES, TOOL_CALLS, ModelTurn, Tokens, ToolCall
from tests.test_structured_member_labels import LINKBASE

BASE = "https://www.sec.gov/Archives/edgar/data/772406/000077240624000020"
# As EDGAR lays out a filing index: documents in one table, the XBRL files in a second "Data Files" table.
INDEX_PAGE = b"""<html><body>
<table class="tableFile" summary="Document Format Files">
<tr><th scope="col">Seq</th><th scope="col">Description</th><th scope="col">Document</th><th scope="col">Type</th><th scope="col">Size</th></tr>
<tr><td>1</td><td>10-K</td><td><a href="/Archives/x/crus-20240330.htm">crus-20240330.htm</a> iXBRL</td><td>10-K</td><td>2000000</td></tr>
<tr><td>2</td><td>EX-21</td><td><a href="/Archives/x/exhibit211.htm">exhibit211.htm</a></td><td>EX-21</td><td>3000</td></tr>
</table>
<table class="tableFile" summary="Data Files">
<tr><th scope="col">Seq</th><th scope="col">Description</th><th scope="col">Document</th><th scope="col">Type</th><th scope="col">Size</th></tr>
<tr><td>6</td><td>XBRL TAXONOMY EXTENSION SCHEMA</td><td><a href="/Archives/x/crus-20240330.xsd">crus-20240330.xsd</a></td><td>EX-101.SCH</td><td>40000</td></tr>
<tr><td>9</td><td>XBRL TAXONOMY EXTENSION LABEL LINKBASE</td><td><a href="/Archives/x/crus-20240330_lab.xml">crus-20240330_lab.xml</a></td><td>EX-101.LAB</td><td>90000</td></tr>
</table></body></html>"""


def entry(**more):
    return {"slot": "cirrus_2024", "cik": "0000772406", "accession": "0000772406-24-000020", "status": "ok", "is_inline_xbrl": True,
            "documents": [{"name": "crus-20240330.htm", "path": "filings/semis/cirrus_2024/crus-20240330.htm"}], **more}


class Http:
    def __init__(self, linkbase=LINKBASE):
        self.linkbase, self.urls = linkbase, []

    def __call__(self, url, **kw):
        self.urls.append(url)
        return INDEX_PAGE if url.endswith("-index.htm") else self.linkbase


class Client:
    def __init__(self, answers):
        self.answers, self.seen = answers, []

    def turn(self, request, callbacks):
        text = request.history[0]["text"]
        self.seen.append(text)
        return ModelTurn("", [ToolCall("1", "record_member", self.answers[text])], TOOL_CALLS, Tokens(input=80, output=10))


class Base(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": f"{directory.name}/data", "EDGAR_CACHE_DIR": f"{directory.name}/cache"})
        environment.start()
        self.addCleanup(environment.stop)


class LabelLinkbase(Base):
    def test_the_listed_linkbase_is_saved_beside_the_filing_and_pinned_in_its_entry(self):
        filing, http = entry(), Http()
        self.assertEqual(xbrl_members.fetch_label_linkbase(self.root, filing, http), "saved")
        pinned = filing["label_linkbase"]
        self.assertEqual((pinned["path"], pinned["url"], pinned["type"]),
                         ("filings/semis/cirrus_2024/crus-20240330_lab.xml", f"{BASE}/crus-20240330_lab.xml", "EX-101.LAB"))
        self.assertEqual(http.urls, [f"{BASE}/0000772406-24-000020-index.htm", f"{BASE}/crus-20240330_lab.xml"])
        self.assertEqual(len(filing["documents"]), 1)        # documents[1:] are read as EX-21 exhibits
        self.assertEqual(xbrl_members.saved_labels(self.root, filing)["crus_AppleIncMember"], "Apple Inc. [Member]")
        again = Http()
        self.assertEqual(xbrl_members.fetch_label_linkbase(self.root, filing, again), "pinned")
        self.assertEqual(again.urls, [])

    def test_different_bytes_for_a_pinned_linkbase_are_refused(self):
        filing = entry()
        xbrl_members.fetch_label_linkbase(self.root, filing, Http())
        (self.root / filing["label_linkbase"]["path"]).unlink()
        with self.assertRaises(LinkgraphError):
            xbrl_members.fetch_label_linkbase(self.root, filing, Http(linkbase=LINKBASE + b"<!-- revised -->"))
        (self.root / filing["label_linkbase"]["path"]).write_bytes(b"edited")
        with self.assertRaises(LinkgraphError):
            xbrl_members.saved_labels(self.root, filing)

    def test_a_filing_without_a_linkbase_keeps_the_name_read_from_its_member_id(self):
        self.assertEqual(xbrl_members.saved_labels(self.root, entry()), {})
        self.assertEqual(xbrl_members.member_name("amat:SamsungElectronicsCo.Ltd.Member", {}), "Samsung Electronics Co. Ltd.")
        self.assertEqual(xbrl_members.member_name("crus:AppleIncMember", {"crus_AppleIncMember": "Apple Inc. [Member]"}), "Apple Inc.")

    def test_the_fetch_pins_every_inline_filing_and_fetches_a_filing_in_two_manifests_once(self):
        manifest = {"schema": 1, "slots": {"cirrus_2024": entry(), "cirrus_2012": entry(slot="cirrus_2012", is_inline_xbrl=False)}}
        for name in ("a.json", "b.json"):
            (self.root / name).write_text(json.dumps(manifest), encoding="utf-8")
        http = Http()
        with mock.patch("builtins.print"):
            self.assertEqual(xbrl_members.fetch(self.root, ["a.json", "b.json"], http), 0)
        self.assertEqual(len(http.urls), 2)
        for name in ("a.json", "b.json"):
            saved = json.loads((self.root / name).read_text(encoding="utf-8"))["slots"]
            self.assertEqual(saved["cirrus_2024"]["label_linkbase"]["name"], "crus-20240330_lab.xml")
            self.assertNotIn("label_linkbase", saved["cirrus_2012"])


class Judgement(Base):
    def test_one_company_links_its_name_several_link_each_and_anonymous_none(self):
        cases = {
            "Apple Inc.": ({"kind": "one_company"}, ("one_company", ["Apple Inc."])),
            "Lam Research Corporation and Applied Materials, Inc.": (
                {"kind": "several_companies", "companies": ["Lam Research Corporation", "Applied Materials, Inc."]},
                ("several_companies", ["Lam Research Corporation", "Applied Materials, Inc."])),
            "Distributor A": ({"kind": "anonymous"}, ("anonymous", [])),
            "Samsung and Apple": ({"kind": "several_companies", "companies": ["Samsung", "Huawei"]}, ("invalid_judgement", [])),
            "Customer 7": ({"kind": "unsure"}, ("invalid_judgement", [])),
        }
        for text, (answer, expected) in cases.items():
            with self.subTest(text=text):
                self.assertEqual(xbrl_members.counterparties(answer, text), expected)
        self.assertEqual(xbrl_members.counterparties(None, "Apple Inc."), ("awaiting_judgement", []))

    def test_links_read_the_cache_for_the_model_the_judge_recorded(self):
        self.assertEqual(xbrl_members.judgement(self.root, "Apple Inc."), ("awaiting_judgement", []))
        client = Client({"Apple Inc.": {"kind": "one_company"}, "Distributor A": {"kind": "anonymous"}})
        asked = xbrl_members.judge_members({"Apple Inc.", "Distributor A"}, self.root, client, "m", PROFILES["claude-haiku-5-5"], 1.0)
        self.assertEqual(asked.requests, 2)
        self.assertEqual(xbrl_members.judged_model(self.root), "m")
        self.assertEqual(xbrl_members.judgement(self.root, "Apple Inc."), ("one_company", ["Apple Inc."]))
        self.assertEqual(xbrl_members.judgement(self.root, "Distributor A"), ("anonymous", []))
        self.assertEqual(xbrl_members.judgement(self.root, "Customer B"), ("awaiting_judgement", []))
        again = Client({})
        xbrl_members.judge_members({"Apple Inc."}, self.root, again, "m", PROFILES["claude-haiku-5-5"], 1.0)
        self.assertEqual(again.seen, [])

    def test_a_filing_s_members_link_by_their_cached_judgement(self):
        filing = entry()
        xbrl_members.fetch_label_linkbase(self.root, filing, Http())
        answers = {"Apple Inc.": {"kind": "one_company"}, "Distributor A": {"kind": "unnamed_company"},
                   "Other Customers": {"kind": "anonymous"},
                   "Lam Research Corporation and Applied Materials, Inc.": {
                       "kind": "several_companies", "companies": ["Lam Research Corporation", "Applied Materials, Inc."]},
                   "Customer Seven": {"kind": "several_companies", "companies": ["Intel"]}}
        xbrl_members.judge_members(set(answers), self.root, Client(answers), "m", PROFILES["claude-haiku-5-5"], 1.0)
        members = {"crus:AppleIncMember": ["SalesRevenueNet"], "crus:LamAndAmatMember": ["AccountsReceivable"],
                   "crus:DistributorAMember": ["SalesRevenueNet"], "crus:CustomerSevenMember": ["SalesRevenueNet"],
                   "crus:OtherCustomersMember": ["SalesRevenueNet"],
                   "crus:CustomerBMember": ["SalesRevenueNet"]}
        links, kinds = xbrl_members.customer_links(self.root, filing, members)
        self.assertEqual(links, [("Apple Inc.", "crus:AppleIncMember", ["SalesRevenueNet"]),
                                 ("Lam Research Corporation", "crus:LamAndAmatMember", ["AccountsReceivable"]),
                                 ("Applied Materials, Inc.", "crus:LamAndAmatMember", ["AccountsReceivable"])])
        self.assertEqual(kinds, {"one_company": 1, "several_companies": 1, "unnamed_company": 1, "anonymous": 1, "invalid_judgement": 1,
                                 "awaiting_judgement": 1})
        self.assertEqual(xbrl_members.anonymous_members(self.root, filing, members),
                         [("Distributor A", "crus:DistributorAMember", ["SalesRevenueNet"])])

    def test_the_command_checks_prices_before_reading_filings_and_reports_the_judgements(self):
        names = mock.patch.object(xbrl_members, "corpus_member_names", return_value={"Apple Inc.", "Customer B"})
        unpriced = mock.patch("linkgraph.extract.llm_arm.client_for", return_value=(Client({}), "m", None))
        with names as listed, unpriced, self.assertRaises(SystemExit):
            xbrl_members.main(["--root", str(self.root), "--judge", "--model", "x:m"])
        listed.assert_not_called()
        client = Client({"Apple Inc.": {"kind": "one_company"}, "Customer B": {"kind": "anonymous"}})
        priced = mock.patch("linkgraph.extract.llm_arm.client_for", return_value=(client, "m", PROFILES["claude-haiku-5-5"]))
        with names, priced, mock.patch("builtins.print") as printed:
            self.assertEqual(xbrl_members.main(["--root", str(self.root), "--judge", "--model", "x:m", "--budget", "1"]), 0)
        self.assertIn('{"anonymous": 1, "one_company": 1}', printed.call_args_list[-1].args[0])
        with names, mock.patch("builtins.print") as printed:
            self.assertEqual(xbrl_members.main(["--root", str(self.root)]), 0)
        self.assertIn("(m)", printed.call_args_list[-1].args[0])

    def test_the_question_s_version_follows_its_wording(self):
        self.assertRegex(xbrl_members.QUESTION.version, r"^xbrl_member-[0-9a-f]{12}$")
        self.assertEqual(xbrl_members.QUESTION.tool["input_schema"]["properties"]["kind"]["enum"],
                         [xbrl_members.ONE, xbrl_members.SEVERAL, xbrl_members.UNNAMED, xbrl_members.ANONYMOUS])
        self.assertIsInstance(xbrl_members.QUESTION, judge.Question)


if __name__ == "__main__":
    unittest.main()
