"""A small ISO 20275 list in the shape of GLEIF's code-list file, pinned through `legal_forms.save` for the whole test run.

It keeps the forms the tests name, with "Co." used in the US and China. It says nothing about the real list."""

import csv
import io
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


COLUMNS = ("ELF Code", "Country of formation", "Country Code (ISO 3166-1)", "Entity Legal Form name Local name",
           "Entity Legal Form name Transliterated name (per ISO 01-140-10)", "Abbreviations Local language",
           "Abbreviations transliterated", "ELF Status ACTV/INAC")


LATEST = "https://www.gleif.org/lei-data/code-lists/2026-02-19-elf-code-list-v1.6.csv"


def code_list(records=RECORDS, columns=COLUMNS) -> bytes:
    """The records as the code-list CSV: one row per form and language, and the placeholder 8888 with no country."""
    held = io.StringIO()
    writer = csv.writer(held, quoting=csv.QUOTE_ALL)
    writer.writerow(columns)
    writer.writerow(["8888"] + [""] * (len(columns) - 1))
    for record in records:
        attributes = record["attributes"]
        for name in attributes["names"]:
            row = {"ELF Code": attributes["code"], "Country Code (ISO 3166-1)": attributes["countryCode"],
                   "Entity Legal Form name Local name": name["localName"] or "",
                   "Entity Legal Form name Transliterated name (per ISO 01-140-10)": name["transliteratedName"] or "",
                   "Abbreviations Local language": name["localAbbreviations"],
                   "Abbreviations transliterated": name["transliteratedAbbreviations"], "ELF Status ACTV/INAC": "ACTV"}
            writer.writerow([row.get(column, "") for column in columns])
    return held.getvalue().encode("utf-8")


def served(records=RECORDS, columns=COLUMNS) -> dict[str, bytes]:
    return {legal_forms.PAGE: f'<a href="{LATEST}">CSV</a>'.encode(), LATEST: code_list(records, columns)}


def install() -> Path:
    folder = Path(tempfile.mkdtemp())
    legal_forms.save(folder, get=served().__getitem__)
    legal_forms.FOLDER = folder
    return folder
