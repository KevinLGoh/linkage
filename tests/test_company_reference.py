import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from linkgraph.store.company_reference import filing_profile, load_logos, sec_reference


class CompanyReferenceTests(unittest.TestCase):
    def catalogue(self, root: Path, mention: str = "Our investor relations website is http://ir.example.com."):
        filing_url = "https://www.sec.gov/Archives/edgar/data/42/abc/filing.htm"
        filing = root / "filing.htm"
        filing.write_text(f"<html><body><p>{mention}</p></body></html>", encoding="utf-8")
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'
        (root / "mark.svg").write_bytes(svg)
        entry = {"filing": filing_url, "filing_website": "http://ir.example.com", "company_domain": "example.com",
                 "official_site": "https://ir.example.com/overview", "brand_page": "https://news.example.com/media",
                 "logo_url": "https://images.example.net/company.svg", "asset": "mark.svg",
                 "sha256": hashlib.sha256(svg).hexdigest()}
        documents = {"filing": {"url": filing_url, "files": [{"url": filing_url, "path": str(filing), "type": "10-K"}]}}
        return root / "catalogue.json", entry, documents, svg

    def test_catalogue_bundles_only_companies_in_the_graph(self):
        with tempfile.TemporaryDirectory() as folder:
            catalogue, entry, documents, svg = self.catalogue(Path(folder))
            catalogue.write_text(json.dumps({"business:some-company": entry, "business:other": {}}), encoding="utf-8")
            logos, warnings = load_logos(catalogue, {"business:some-company": {"0000000042"}}, documents)
            self.assertEqual(warnings, [])
            self.assertEqual(set(logos), {"business:some-company"})
            logo = logos["business:some-company"]
            self.assertEqual(logo["brand_page"], entry["brand_page"])
            self.assertEqual(logo["filing"], entry["filing"])
            self.assertEqual(logo["image"], f"data:image/svg+xml;base64,{base64.b64encode(svg).decode('ascii')}")
            self.assertNotIn("asset", logo)

    def test_unverified_site_or_filing_never_bundles_a_logo(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mention, destination, cik in (
                ("See https://ir.example.com.evil.test.", "https://ir.example.com", "0000000042"),
                ("<script>https://ir.example.com</script>", "https://ir.example.com", "0000000042"),
                ("See https://ir.example.com.", "https://ir.example.com.evil.test", "0000000042"),
                ("See https://ir.example.com.", "https://ir.example.com", "0000000100"),
            ):
                with self.subTest(mention=mention, destination=destination, cik=cik):
                    catalogue, entry, docs, _ = self.catalogue(root, mention)
                    catalogue.write_text(json.dumps({"business:some-company": {**entry, "official_site": destination}}), encoding="utf-8")
                    logos, warnings = load_logos(catalogue, {"business:some-company": {cik}}, docs)
                    self.assertEqual(logos, {})
                    self.assertEqual(len(warnings), 1)

    def test_missing_or_changed_image_preserves_source_and_uses_initials(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            catalogue, entry, docs, _ = self.catalogue(root)
            catalogue.write_text(json.dumps({"business:pending": {**entry, "asset": "unavailable.svg"}, "business:changed": entry}),
                                 encoding="utf-8")
            (root / "mark.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/></svg>', encoding="utf-8")
            logos, warnings = load_logos(catalogue, {"business:pending": {"0000000042"}, "business:changed": {"0000000042"}}, docs)
            self.assertEqual(set(logos), {"business:pending", "business:changed"})
            self.assertEqual(len(warnings), 2)
            for logo in logos.values():
                self.assertEqual(logo["logo_url"], entry["logo_url"])
                self.assertNotIn("image", logo)

    def test_filing_cover_keeps_tickers_with_their_exchange(self):
        with tempfile.TemporaryDirectory() as folder:
            filing = Path(folder) / "filing.htm"
            filing.write_text('''
              <ix:nonNumeric name="dei:EntityAddressCityOrTown" contextRef="base"><span>Santa Clara</span></ix:nonNumeric>
              <ix:nonNumeric name="dei:EntityAddressStateOrProvince" contextRef="base">California</ix:nonNumeric>
              <ix:nonNumeric name="dei:TradingSymbol" contextRef="one">ACME</ix:nonNumeric>
              <ix:nonNumeric name="dei:SecurityExchangeName" contextRef="two">NYSE American</ix:nonNumeric>
              <ix:nonNumeric name="dei:TradingSymbol" contextRef="two">ACME.B</ix:nonNumeric>
              <ix:nonNumeric name="dei:SecurityExchangeName" contextRef="one">Nasdaq</ix:nonNumeric>
            ''', encoding="utf-8")
            url = "https://www.sec.gov/Archives/edgar/data/42/abc/filing.htm"
            profile = filing_profile({"url": url, "files": [{"url": url, "path": str(filing), "type": "10-K"}]})
            self.assertEqual(profile, {"cik": "0000000042", "office": "Santa Clara, California",
                                       "listings": [("ACME", "Nasdaq"), ("ACME.B", "NYSE American")]})

    def test_saved_reference_keeps_listings_and_business_address_separate(self):
        fields = sec_reference({"addresses": {"business": {"city": "City", "stateOrCountryDescription": "Region"}},
                                "tickers": ["EX", "EX.B"], "exchanges": ["Nasdaq", "NYSE"]})
        self.assertEqual(fields, {"office": "City, Region", "listings": [("EX", "Nasdaq"), ("EX.B", "NYSE")]})
        self.assertEqual(sec_reference({"tickers": ["EX", "EX.B"], "exchanges": ["NYSE"]}), {})
