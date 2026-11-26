"""Spreadsheet-safe cell text: neutralises formula injection in issuer-supplied strings."""

from __future__ import annotations

import re
from typing import Any


_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?([eE][+-]?\d+)?$")


def _escape(value: Any, excel_safe: bool) -> Any:
    """
    Neutralise spreadsheet formula injection in text cells.

    Issuer-supplied row labels are untrusted text. A label beginning with '='
    executes as a formula in Excel and Sheets.

    A string that is *entirely* a plain number is left alone. Some numeric
    metadata reaches the writer as text rather than as a Decimal, and the
    XBRL decimals attribute is the case that matters: every negative value,
    "-6" and the like, was being written as "'-6". Harmless in a spreadsheet,
    but decimals is part of the validation comparison key, so it turned into
    hundreds of false mismatches for anyone diffing against the instance.

    The security property is unchanged. A payload only escapes escaping if the
    whole string parses as a number, so "-2+3+cmd|' /C calc'!A0" is still
    quoted; "-6" is not. Non-finite spellings such as "-Infinity" do not match
    the pattern and stay escaped.
    """
    if not excel_safe or not isinstance(value, str) or not value:
        return value
    if _PLAIN_NUMBER.match(value):
        return value
    return "'" + value if value[0] in _FORMULA_START else value
