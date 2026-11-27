"""Each model arm writes its run under a name with the model and its code tag, and prints a path the runbook reads."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.annotation import runbook
from linkgraph.extract import arm_tags, hybrid, llm_arm, verify
from linkgraph.llm.model import PROFILES

SHEET = ("row_id,frame,slot,issuer,section,heading,text,relationships,notes\n"
         'h001,rule_named,x_2024,Example Corp,item_7,,"In fiscal 2024, Apple Inc. accounted for 25% of net revenue.",,\n')
FOUND = {"h001": [{"counterparty": "Apple Inc.", "role": "customer", "status": "current", "exposure": "25% revenue",
                   "quote": "Apple Inc. accounted for 25% of net revenue"}]}


class ArmOutputTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.sheet = self.root / "relations_fresh.csv"
        self.sheet.write_text(SHEET, encoding="utf-8")
        for patch in (mock.patch.object(llm_arm, "PREDICTIONS", self.root / "runs"),
                      mock.patch.object(llm_arm, "CACHE", self.root / "cache"),
                      mock.patch.object(llm_arm, "client_for", lambda spec: (object(), "vendor/m", PROFILES["claude-haiku-5-5"]))):
            patch.start()
            self.addCleanup(patch.stop)

    def main(self, module, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(module.main([str(self.sheet), *args, "--model", "m", "--budget", "1"]), 0)
        printed = runbook.PREDICTIONS.search(out.getvalue())
        self.assertIsNotNone(printed, out.getvalue())
        path = Path(printed.group(1).strip())
        self.assertTrue(path.exists())
        return path

    def test_the_llm_arm_names_its_run_by_model_and_code(self):
        result = {"predictions": FOUND, "requests": 1, "spent_usd": 0.0, "dropped_quotes": 0, "failed": 0}
        with mock.patch.object(llm_arm, "run", return_value=result):
            path = self.main(llm_arm)
        self.assertEqual(path.name, f"llm_{llm_arm.PROMPT_VERSION}_vendor_m_{arm_tags.tag('llm')}.json")
        self.assertEqual(json.loads(path.read_text()), FOUND)

    def test_the_hybrid_names_its_run_by_model_and_code(self):
        result = {"predictions": FOUND, "routed": 1, "requests": 1, "spent_usd": 0.0, "failed": 0, "dropped_quotes": 0}
        with mock.patch.object(hybrid, "run", return_value=result):
            path = self.main(hybrid)
        self.assertEqual(path.name, f"hybrid_{hybrid.PROMPT_VERSION}_vendor_m_{arm_tags.tag('hybrid')}.json")

    def test_the_rules_check_names_its_run_by_model_and_code(self):
        result = {"predictions": FOUND, "verdicts": {}, "claims": 1, "requests": 1, "spent_usd": 0.0, "failed": 0, "unverified": 0}
        with mock.patch.object(verify, "verify", return_value=result):
            path = self.main(verify, "--rules")
        self.assertEqual(path.name, f"rules_vendor_m_{arm_tags.tag('verify_rules')}.verified.json")

    def test_a_run_under_other_code_writes_beside_the_first(self):
        result = {"predictions": FOUND, "requests": 1, "spent_usd": 0.0, "dropped_quotes": 0, "failed": 0}
        with mock.patch.object(llm_arm, "run", return_value=result):
            first = self.main(llm_arm)
            with mock.patch.object(arm_tags, "tag", return_value="code-0123456789ab"):
                second = self.main(llm_arm)
        self.assertNotEqual(first, second)
        self.assertTrue(first.exists() and second.exists())


if __name__ == "__main__":
    unittest.main()
