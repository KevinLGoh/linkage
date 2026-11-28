"""The --jobs option of the section join's command, on made-up filings in a temporary manifest: the same report as a
serial run, one filing lost for each worker that dies or stalls, and edgartools directories of each worker's own.

A patch in this process does not reach a spawned worker, so the workers run `_work` below, which puts made-up hints in
place of edgartools inside the worker itself. Nothing here needs edgartools."""

import contextlib
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from linkgraph.structured import edgartools, sections

from .test_structured_sections import ALL, filing_html

DIE, STALL = "DIE-IN-THE-WORKER", "STALL-IN-THE-WORKER"
RECORD = "LINKGRAPH_JOBS_TEST_RECORD"
_REAL_WORK = sections._work


def _hints(html: str, form: str) -> edgartools.SectionHints:
    if DIE in html:
        os._exit(3)
    if STALL in html:
        time.sleep(600)
    if os.environ.get(RECORD):
        with open(os.environ[RECORD], "a") as handle:
            handle.write(json.dumps([os.getpid(), os.environ["EDGAR_LOCAL_DATA_DIR"], os.environ["EDGAR_CACHE_DIR"]]) + "\n")
    return edgartools.SectionHints("edgartools", edgartools.PINNED_VERSION, form, ALL, (("lxml", "6.2.0"),))


def _work(link) -> None:
    sections._edgartools.section_hints = _hints
    _REAL_WORK(link)


WORDS = ("widgets", "gadgets", "sprockets", "gizmos", "valves")


def filing(word: str, marker: str = "") -> bytes:
    return filing_html().replace(b"widgets", word.encode()).replace(b"</body>", f"<p>{marker}</p></body>".encode() if marker else b"</body>")


class Jobs(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        environment = mock.patch.dict(os.environ, {"EDGAR_LOCAL_DATA_DIR": str(self.folder / "edgar" / "data"),
                                                   "EDGAR_CACHE_DIR": str(self.folder / "edgar" / "cache")})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(RECORD, None)

    def manifest(self, name: str, documents: dict[str, bytes]) -> Path:
        slots = {}
        for slot, raw in documents.items():
            (self.folder / slot).mkdir(exist_ok=True)
            (self.folder / slot / "x.htm").write_bytes(raw)
            slots[slot] = {"form": "10-K", "documents": [{"type": "10-K", "name": "x.htm", "path": f"{slot}/x.htm"},
                                                         {"type": "EX-21", "name": "ex21.htm", "path": f"{slot}/ex21.htm"}]}
        path = self.folder / name
        path.write_text(json.dumps({"slots": slots}))
        return path

    def run_command(self, manifest: Path, out: str, *options: str) -> dict:
        target = self.folder / out
        with contextlib.redirect_stdout(io.StringIO()):
            if "--jobs" in options and int(options[options.index("--jobs") + 1]) > 1:
                with mock.patch.object(sections, "_work", _work):
                    sections.main(["--manifest", str(manifest), "--out", str(target), *options])
            else:
                with mock.patch.object(sections._edgartools, "section_hints", _hints):
                    sections.main(["--manifest", str(manifest), "--out", str(target), *options])
        return json.loads(target.read_text())

    def good(self) -> dict[str, bytes]:
        return {f"slot_{word}": filing(word) for word in WORDS}

    def test_two_workers_write_the_serial_report_byte_for_byte(self):
        manifest = self.manifest("manifest.json", self.good())
        serial = self.run_command(manifest, "serial.json")
        pooled = self.run_command(manifest, "pooled.json", "--jobs", "2")
        self.assertEqual((self.folder / "pooled.json").read_bytes(), (self.folder / "serial.json").read_bytes())
        self.assertEqual((serial["failures"], list(serial["joins"])), ({}, [f"slot_{word}" for word in WORDS]))
        self.assertEqual(pooled["summary"]["rows"], 4 * len(WORDS))
        self.assertEqual(len({join["content_sha256"] for join in serial["joins"].values()}), len(WORDS))

    def test_a_worker_that_dies_or_stalls_fails_only_its_own_filing(self):
        good = self.good()
        serial = self.run_command(self.manifest("good.json", good), "serial.json")
        mixed = {**dict(list(good.items())[:2]), "slot_dies": filing("dies", DIE), "slot_stalls": filing("stalls", STALL),
                 **dict(list(good.items())[2:])}
        started = time.monotonic()
        pooled = self.run_command(self.manifest("mixed.json", mixed), "pooled.json", "--jobs", "2", "--limit", "2")
        self.assertLess(time.monotonic() - started, 120)
        self.assertEqual(pooled["failures"], {"slot_dies": sections.DIED,
                                              "slot_stalls": "not read within 2 seconds, so its worker was stopped"})
        self.assertEqual(pooled["joins"], serial["joins"])
        self.assertEqual(pooled["summary"], serial["summary"])

    def test_each_worker_has_edgartools_directories_of_its_own(self):
        record = self.folder / "directories.jsonl"
        os.environ[RECORD] = str(record)
        self.run_command(self.manifest("manifest.json", self.good()), "pooled.json", "--jobs", "2")
        seen = [json.loads(line) for line in record.read_text().splitlines()]
        self.assertEqual(len(seen), len(WORDS))
        workers = {pid for pid, *_ in seen}
        self.assertTrue(1 <= len(workers) <= 2 and os.getpid() not in workers)
        for pid, data, cache in seen:
            self.assertEqual((data, cache), (str(self.folder / "edgar" / "data" / f"worker-{pid}"),
                                             str(self.folder / "edgar" / "cache" / f"worker-{pid}")))
        self.assertEqual(os.environ["EDGAR_CACHE_DIR"], str(self.folder / "edgar" / "cache"))


if __name__ == "__main__":
    unittest.main()
