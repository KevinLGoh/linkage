"""French 49-industry SIC definitions: the parser, a registrant's SEC code to its industry, and the pinned fetch. Offline."""

import io
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:      # the research code needs numpy; the rest of the suite does not
    np = None

from linkgraph.core.errors import LinkgraphError

if np is not None:
    from linkgraph.research import industries
    from linkgraph.research.industries import industry_intervals, industry_of, parse_sic_definitions

# The published layout, cut down: a header line per industry, then its inclusive ranges.
DEFINITIONS = """ 1 Agric  Agriculture
          0100-0199 Agricultural production - crops
          0200-0299 Agricultural production - livestock

34 Chips  Electronic Equipment
          3600-3600 Electronic and other electrical equipment
          3670-3679 Electronic components
          3674-3674 Semiconductors and related devices

35 LabEq  Measuring and Control Equipment
          3820-3827 Laboratory apparatus

36 Other  Almost Nothing
          4950-4959 Sanitary services
          3674-3674 A later range the first match shadows
"""


def history(cik, sic):
    return {"cik": cik, "name": f"R{cik}", "sic": sic}


@unittest.skipIf(np is None, "needs numpy")
class DefinitionsTest(unittest.TestCase):
    def test_the_layout_parses_into_labelled_ranges(self):
        parsed = parse_sic_definitions(DEFINITIONS)
        self.assertEqual([i.label for i in parsed], ["Agric", "Chips", "LabEq", "Other"])
        self.assertEqual(parsed[1].ranges, ((3600, 3600), (3670, 3679), (3674, 3674)))
        self.assertEqual((parsed[1].number, parsed[1].name), (34, "Electronic Equipment"))

    def test_a_code_takes_the_first_industry_holding_it_and_none_outside_every_range(self):
        parsed = parse_sic_definitions(DEFINITIONS)
        self.assertEqual(industry_of("3674", parsed), "Chips")
        self.assertEqual(industry_of(3827, parsed), "LabEq")
        self.assertIsNone(industry_of("3559", parsed))
        self.assertIsNone(industry_of("", parsed))

    def test_a_file_without_ranges_is_refused(self):
        for text in ("<html>not found</html>", "          3674-3674 Semiconductors\n"):
            with self.assertRaises(LinkgraphError):
                parse_sic_definitions(text)

    def test_registrants_map_to_open_intervals_by_security_id(self):
        parsed = parse_sic_definitions(DEFINITIONS)
        found = industry_intervals([history("0000002488", "3674"), history("707549", "3559"), history("319201", "3827")],
                                   parsed)
        self.assertEqual(found, {"cik:0000002488": [(None, None, "Chips")], "cik:0000319201": [(None, None, "LabEq")]})

    def test_the_intervals_feed_the_bars_source(self):
        from linkgraph.research.sources import BenchmarkReturns, CsvBarsSource
        with tempfile.TemporaryDirectory() as folder:
            bars = Path(folder) / "bars.csv"
            bars.write_text("security,date,open,high,low,close,volume,market_cap,total_return\n"
                            "cik:0000002488,2020-01-02,1,1,1,1,1,1,0\n", encoding="utf-8")
            benchmark = BenchmarkReturns((date(2020, 1, 2),), np.array([0.0]), np.array([[0.0, 0.0]]), ("LabEq", "Chips"))
            source = CsvBarsSource(bars, industry_intervals([history("2488", "3674")], parse_sic_definitions(DEFINITIONS)),
                                   benchmark, survivorship_free=False, source="test")
            self.assertEqual(source.load(date(2020, 1, 1), date(2020, 1, 31)).industry.tolist(), [[1]])


@unittest.skipIf(np is None, "needs numpy")
class FetchTest(unittest.TestCase):
    def test_the_archive_is_unpacked_pinned_and_read_back(self):
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, "w") as archive:
            archive.writestr("Siccodes49.txt", DEFINITIONS)
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(industries.public, "fetch", return_value=packed.getvalue()) as fetched:
            entry = industries.fetch_sic_definitions(Path(folder))
            parsed = industries.read_sic_definitions(Path(folder) / industries.SIC_DEFINITIONS_FILE)
            (Path(folder) / industries.SIC_DEFINITIONS_FILE).write_text(DEFINITIONS + " ", encoding="latin-1")
            with self.assertRaises(LinkgraphError):
                industries.read_sic_definitions(Path(folder) / industries.SIC_DEFINITIONS_FILE)
        fetched.assert_called_once_with(industries.FRENCH + "Siccodes49.zip")
        self.assertEqual(entry["url"], industries.FRENCH + "Siccodes49.zip")
        self.assertEqual(len(parsed), 4)


if __name__ == "__main__":
    unittest.main()
