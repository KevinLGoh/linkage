"""A small ISO 20275 list in the API's paged shape, pinned through `legal_forms.save` for the whole test run.

It keeps the forms the tests name, with "Co." used in the US and China. It says nothing about the real list."""

import json
import tempfile
from pathlib import Path

from linkgraph.reference import legal_forms


def record(code, country, local, abbreviations="", transliterated=None, transliterated_abbreviations=""):
    return {"type": "entity-legal-forms", "id": code,
            "attributes": {"code": code, "countryCode": country,
                           "names": [{"localName": local, "transliteratedName": transliterated,
                                      "localAbbreviations": abbreviations,
                                      "transliteratedAbbreviations": transliterated_abbreviations}]}}


RECORDS = [
    record("US01", "US", "Corporation", "Corp.;Inc.;Incorporated;Co."),
    record("US02", "US", "Limited Liability Company", "LLC;L.L.C."),
    record("GB01", "GB", "Private Limited Company", "Ltd.;Limited"),
    record("GB02", "GB", "Public Limited Company", "PLC"),
    record("DE01", "DE", "Aktiengesellschaft", "AG"),
    record("DE02", "DE", "Gesellschaft mit beschränkter Haftung", "GmbH"),
    record("JP01", "JP", "株式会社", "", "Kabushiki Kaisha", "K.K."),
    record("CN01", "CN", "有限公司", "", "Company Limited", "Co., Ltd.;Co."),
    record("NL01", "NL", "Naamloze vennootschap", "N.V."),
    record("NL02", "NL", "Besloten vennootschap", "B.V."),
    record("FR01", "FR", "Société anonyme", "SA"),
    record("SG01", "SG", "Private Company Limited by Shares", "Pte. Ltd."),
    record("EE01", "EE", "Osaühing", "OÜ"),
    record("TR01", "TR", "Anonim Şirket", "A.Ş."),
]


def pages(records=RECORDS, size=5):
    """Each page's URL to its bytes, linked by `links.next` from the URL `fetch_records` starts at."""
    first = f"{legal_forms.URL}?page[size]={legal_forms.PAGE_SIZE}&page[number]=1"
    urls = [first] + [f"{legal_forms.URL}?page[number]={n}" for n in range(2, len(records) // size + 2)]
    out = {}
    for n, url in enumerate(urls):
        chunk = records[n * size:(n + 1) * size]
        links = {"next": urls[n + 1]} if n + 1 < len(urls) else {}
        out[url] = json.dumps({"data": chunk, "links": links, "meta": {"pagination": {"total": len(records)}}}).encode()
    return out


def install() -> Path:
    folder = Path(tempfile.mkdtemp())
    legal_forms.save(folder, get=pages().__getitem__)
    legal_forms.FOLDER = folder
    return folder
