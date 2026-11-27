"""
Filing-level XBRL extraction. This is the canonical route for analysing a
specific filing.

Why it beats the Company Facts API for single-filing work: Company Facts only
aggregates facts that use a standard taxonomy and apply to the whole entity.
That drops the two things you most often want out of a 10-K, company extension
concepts and dimensional facts. The filing's own instance has all of it, plus
the exact scale, sign, decimals, unit and context behind every number.

Route preference, most trustworthy option first:

  1. SEC's extracted XBRL instance (*_htm.xml), present alongside every modern
     Inline XBRL filing. SEC has already applied the Inline transformations, so
     the values are canonical lexical XBRL and a plain XML parser is enough.
  2. The submitted instance (EX-101.INS) for older XBRL filings, which use
     ordinary names such as aapl-20180929.xml rather than the _htm.xml pattern.
  3. Direct Inline XBRL parsing, as a fallback.

That ordering is a correctness decision, not a cost one. Reading ix: elements
means interpreting displayed characters, which is only safe once the fact's
declared `format` transformation has been applied. Preferring the extracted
instance hands that problem to SEC. The transformation subset below exists for
the fallback path, and anything outside it is flagged rather than guessed.
"""

from __future__ import annotations

import hashlib
import io
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any, Iterable

from ..core import status as status_module
from ..core import evidence_ids as _ev
from ..sources.sec.filings import filing_base_url, filing_directory
from ..sources.sec.transport import http_get
from ..core.errors import LinkgraphError
from ..core.refs import now_iso, sha256
from .taxonomy import is_custom_concept

__all__ = [
    "FACT_COLUMNS",
    "parse_inline_xbrl",
    "parse_xbrl_instance",
    "find_instance_document",
    "instance_candidates",
    "apply_transform",
    "candidate_parse",
    "annotate_duplicates",
    "duplicate_status",
    "rounding_interval",
]

FACT_COLUMNS = [
    # identity
    "cik", "company_name", "ticker", "form", "accession", "filing_date", "report_date",
    # concept
    "taxonomy", "concept", "qname", "namespace_uri", "is_custom",
    # value
    "raw_text", "display_value", "scale", "sign", "decimals", "normalized_value",
    "candidate_value",
    "value_type", "unit", "unit_numerator", "unit_denominator",
    "unit_numerators", "unit_denominators",
    "format", "transformation_status", "xsi_nil",
    # context
    "period_type", "period_start", "period_end", "context_id",
    "dimensions", "n_dimensions", "axis", "member",
    "dimension_type", "typed_member_value", "typed_member_xml",
    # integrity
    "fact_key", "duplicate_count", "duplicate_status",
    # provenance
    "source_document", "source_url", "source_element_id", "is_hidden",
    "presentation_observed",
    "extraction_route", "source_type", "confidence", "retrieved_at", "source_sha256",
    "status",                                    # v2.32, Stage 1b: additive, see status.py
    # Stage 3: encounter position in the parsed source (before any request filter) and the
    # route-specific evidence identity (xbrl_fact_v1), see evidence.py.
    "source_order", "evidence_id",
]


# ================================================================ transforms

# Inline XBRL Transformation Registry, the numeric rules EDGAR permits.
# Registry versions spell the same rule differently (num-dot-decimal versus
# numdotdecimal), so names are normalised by dropping the prefix and hyphens.
_GROUPING = "\u00a0\u202f\u2009 '`"

_DOT_DECIMAL = {"numdotdecimal", "numcommadot", "numdotdecimalin", "numspacedot"}
_COMMA_DECIMAL = {"numcommadecimal", "numcomma", "numdotcomma", "numspacecomma"}
_FIXED_ZERO = {"fixedzero", "zerodash", "numdash", "nocontentzero"}
_FIXED_EMPTY = {"fixedempty", "nocontent"}


def _normalise_format(fmt: str) -> str:
    return re.sub(r"[-_]", "", (fmt or "").split(":", 1)[-1]).lower()


# ixt-sec:numwordsen as SEC's EDGAR renderer defines it (numwordsenPattern and text2num in the transform module of
# Arelle's EDGAR plugin). The grammar is the definition: a capital only as a word's first letter, nothing above
# quintillion, no digits. A spelling outside it has no value.
_WORD_DASH = "[֊־‐‑‒–—―﹘﹣－-]"
_TO_19 = ("([Oo]ne|[Tt](wo|hree|en|welve|hirteen)|[Ff](our(teen)?|ive|ifteen)|[Ss](ix(teen)?|even(teen)?)"
          "|[Ee](ight(een)?|leven)|[Nn]ine(teen)?)")
_TENS = ("([Tt](wenty|hirty)|[Ff](orty|ifty)|[Ss](ixty|eventy)|[Ee]ighty|[Nn]inety)"
         rf"(({_WORD_DASH}|\s+)([Oo]ne|[Tt](wo|hree)|[Ff](our|ive)|[Ss](ix|even)|[Ee]ight|[Nn]ine))?")
_TO_99 = f"({_TO_19}|{_TENS})"
_HUNDREDS = rf"({_TO_19}\s+[Hh]undred(\s+(and\s+)?{_TO_99})?)"
_TO_999 = f"({_HUNDREDS}|{_TO_99})"
_NUMBER_IN_WORDS = re.compile(
    r"^[ \t\n\r]*(("
    + "".join(rf"({_TO_999}\s+{word}(\s*,\s*|\s+|$))?"
              for word in ("[Qq]uintillion", "[Qq]uadrillion", "[Tt]rillion", "[Bb]illion", "[Mm]illion"))
    + rf"(({_TO_999}\s+[Tt]housand((\s*,\s*|\s+)({_HUNDREDS}|(and\s+)?{_TO_99}))?)|{_HUNDREDS}|{_TO_99})?)"
    + r"|[Zz]ero|[Nn]o(ne)?|[Nn]il)[ \t\n\r]*$")
_WORD_VALUES = {
    "no": 0, "none": 0, "nil": 0, "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_WORD_MAGNITUDES = {"thousand": 10 ** 3, "million": 10 ** 6, "billion": 10 ** 9, "trillion": 10 ** 12,
                    "quadrillion": 10 ** 15, "quintillion": 10 ** 18}


def _number_in_words(raw: str) -> int | None:
    """The integer ixt-sec:numwordsen gives for a number written in English words, or None for any other spelling."""
    if not _NUMBER_IN_WORDS.match(raw):
        return None
    spoken = re.sub(r",|\sand\s", " ", raw.strip().lower())
    words = [word for word in re.split(rf"(?:\s|{_WORD_DASH})+", spoken) if word]
    if not words:
        # Every part of the grammar is optional, so it matches text with no words in it.
        return None
    total = group = 0
    for word in words:
        if word == "hundred":
            group *= 100
        elif word in _WORD_MAGNITUDES:
            total, group = total + group * _WORD_MAGNITUDES[word], 0
        else:
            group += _WORD_VALUES[word]
    return total + group


def apply_transform(raw: str, fmt: str) -> tuple[Decimal | None, str]:
    """
    Turn an Inline XBRL fact's displayed content into its lexical value.

    Returns (value, status). The status is the important half: an unsupported
    transformation must never be silently treated as a plain number, because
    the displayed characters and the fact's actual value can differ.

    The rule for anything outside the implemented registry is: unknown
    transformation means no usable numeric value. "123" under an unimplemented
    format may denote 123, or one hundred and twenty-three thousand, or a date.
    Emitting a number anyway invites an agent that ignores
    transformation_status to consume it, so the value is withheld and the
    optimistic reading is offered separately as candidate_value.

    Two cases a naive reading gets wrong:

      fixed-zero     a dash whose transformation declares the value is zero.
                     In an untagged HTML cell a dash means nothing in
                     particular and must stay blank; here it means 0, and the
                     two cases have to stay separate.
      comma-decimal  "1.234,56" is 1234.56 under num-comma-decimal and
                     1.23456 if you merely strip commas. Common in IFRS filings.
    """
    text = (raw or "").strip()
    name = _normalise_format(fmt)

    if name in _FIXED_ZERO:
        return Decimal(0), "applied"
    if name in _FIXED_EMPTY:
        return None, "applied"
    if name == "numwordsen":
        # A spelling the registry does not have is reported like a format that is not implemented: no value.
        number = _number_in_words(raw or "")
        return (None, "unsupported_format") if number is None else (Decimal(number), "applied")

    if name in _COMMA_DECIMAL:
        cleaned = re.sub(f"[.{re.escape(_GROUPING)}]", "", text).replace(",", ".")
        status = "applied"
    elif name in _DOT_DECIMAL:
        cleaned = re.sub(f"[,{re.escape(_GROUPING)}]", "", text)
        status = "applied"
    elif not name:
        # No format attribute: content must already be a valid decimal.
        cleaned = re.sub(f"[,{re.escape(_GROUPING)}]", "", text)
        status = "no_format"
    else:
        # A transformation exists but is not implemented here. There is no
        # defensible value to report; see candidate_parse().
        return None, "unsupported_format"

    cleaned = cleaned.replace("(", "-").replace(")", "")
    if cleaned in ("", "-", "\u2014", "\u2013"):
        return None, "empty_content" if status == "applied" else status
    try:
        return Decimal(cleaned), status
    except InvalidOperation:
        return None, "failed"


def candidate_parse(raw: str) -> Decimal | None:
    """
    Read displayed characters as a plain number, for reporting only.

    Used for facts whose transformation was not applied. It is written to
    candidate_value, never to display_value or normalized_value, so a caller
    has to opt in to a reading the parser does not stand behind.
    """
    cleaned = re.sub(f"[,{re.escape(_GROUPING)}]", "", (raw or "").strip())
    cleaned = cleaned.replace("(", "-").replace(")", "")
    if cleaned in ("", "-", "\u2014", "\u2013"):
        return None
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def scale_value(value: Decimal | None, scale: str | int | None,
                sign: str | None) -> tuple[Any, Any]:
    """Apply the scale and sign attributes, keeping display and true magnitude."""
    if value is None:
        return "", ""
    display = value
    try:
        raw_scale = str(scale).strip()
        factor = Decimal(10) ** int(raw_scale) if raw_scale not in ("", "None") else Decimal(1)
    except (ValueError, InvalidOperation):
        factor = Decimal(1)
    normalized = display * factor
    if str(sign).strip() == "-":
        display, normalized = -display, -normalized
    return _tidy(display), _tidy(normalized)


def _tidy(value: Decimal) -> Decimal:
    """Drop a meaningless exponent without losing precision. Decimal throughout."""
    normalised = value.normalize()
    if normalised == normalised.to_integral_value():
        try:
            return normalised.quantize(Decimal(1))
        except InvalidOperation:
            return normalised
    return normalised


# ================================================================ helpers

def _local(tag: str) -> str:
    if "}" in tag:
        tag = tag.split("}", 1)[1]
    if ":" in tag:
        tag = tag.split(":", 1)[1]
    return tag.lower()


def _prefix(tag: str) -> str:
    if "}" in tag:
        tag = tag.split("}", 1)[1]
    return tag.split(":", 1)[0].lower() if ":" in tag else ""


_STRIPPED_NS = {"http://www.xbrl.org/2003/iso4217", "http://www.xbrl.org/2003/instance", "http://www.xbrl.org/2009/utr"}


def _measure_name(text: str, namespaces: dict[str, str] | None = None) -> str:
    """The exported unit name: the local part for the three standard measure
    namespaces, decided by the namespace the prefix is bound to (a prefix is
    an alias); the prefix text alone decides only when it is unbound."""
    text = (text or "").strip()
    if ":" in text:
        head, tail = text.split(":", 1)
        ns = (namespaces or {}).get(head, (namespaces or {}).get(head.lower(), ""))
        if ns:
            return tail if ns in _STRIPPED_NS else text
        return tail if head.lower() in ("iso4217", "xbrli", "utr") else text
    return text


ISO4217_NS = "http://www.xbrl.org/2003/iso4217"
XBRLI_NS = "http://www.xbrl.org/2003/instance"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"


def _measure_ns(text: str, namespaces: dict[str, str]) -> str:
    """The namespace URI a measure's prefix is bound to, or "" if unbound."""
    text = (text or "").strip()
    if ":" not in text:
        return ""
    prefix = text.split(":", 1)[0]
    return namespaces.get(prefix, namespaces.get(prefix.lower(), ""))


def classify_value(unit: str, numerator: str, denominator: str,
                   numerator_ns: str = "", denominator_ns: str = "") -> str:
    """
    Name what a unit measures.

    A denominator of shares makes a value per-share. Any other denominator
    makes it per-unit, not a ratio: USD per barrel of oil equivalent is a rate
    with dimensions, not a dimensionless proportion, and calling it a ratio
    invites a caller to treat it as one.

    The measure's namespace decides money: ISO 4217 is a currency, and a
    utr:MWh or utr:gal is not, however many letters it has. v2.16 called any
    three-letter measure monetary and Con Edison's derivative notionals in
    MWh and gal became "currencies", which withheld the single-currency
    fallback on a USD-only filing (v2.17, D17). Prefixes are aliases, so the
    namespace URI is what is tested; the three-letter rule survives only for
    a measure whose prefix is unbound.
    """
    if not unit:
        return "text"
    if denominator:
        return "per_share" if denominator.lower() in ("share", "shares") else "per_unit"
    if "*" in unit:
        return "other"
    low = unit.lower()
    if numerator_ns:
        if numerator_ns == ISO4217_NS:
            return "monetary"
        if numerator_ns == XBRLI_NS:
            return "shares" if low == "shares" else "ratio" if low == "pure" else "other"
        return "other"
    if low == "shares":
        return "shares"
    if low == "pure":
        return "ratio"
    if len(unit) == 3 and unit.isalpha():
        return "monetary"
    return "other"


class _Dimension:
    """
    One axis/member pair on a context.

    Explicit and typed members are not the same thing and must not be flattened
    together. An explicit member is a QName from a taxonomy; a typed member is
    a value inside a filer-defined element, and that value lives in a child
    element, not in the typedMember node's own text. EDGAR permits standard
    typed dimensions while prohibiting custom ones, so they do turn up.
    """

    __slots__ = ("axis", "member", "kind", "xml")

    def __init__(self, axis: str, member: str, kind: str = "explicit", xml: str = "") -> None:
        self.axis = axis
        self.member = member
        self.kind = kind
        self.xml = xml


class _Context:
    __slots__ = ("id", "start", "end", "period_type", "dimensions")

    def __init__(self, cid: str) -> None:
        self.id = cid
        self.start = ""
        self.end = ""
        self.period_type = "instant"
        self.dimensions: list[_Dimension] = []

    def add(self, axis: str, member: str, kind: str = "explicit", xml: str = "") -> None:
        self.dimensions.append(_Dimension(axis, member, kind, xml))

    def as_fields(self) -> dict[str, Any]:
        dims = self.dimensions
        typed = [d for d in dims if d.kind == "typed"]
        return {
            "context_id": self.id,
            "period_type": self.period_type,
            "period_start": self.start,
            "period_end": self.end,
            "dimensions": ";".join(f"{d.axis}={d.member}" for d in dims),
            "n_dimensions": len(dims),
            "axis": dims[0].axis if len(dims) == 1 else "",
            "member": dims[0].member if len(dims) == 1 else "",
            "dimension_type": ";".join(d.kind for d in dims),
            "typed_member_value": ";".join(f"{d.axis}={d.member}" for d in typed),
            "typed_member_xml": " ".join(d.xml for d in typed if d.xml),
        }


class _Unit:
    """
    A unit as measures, not as one numerator and one denominator.

    xbrli:divide permits several measures on each side, and a fixed pair of
    strings silently truncates anything more complex than USD/shares.
    """

    __slots__ = ("id", "numerators", "denominators", "numerator_ns", "denominator_ns")

    def __init__(self, uid: str) -> None:
        self.id = uid
        self.numerators: list[str] = []
        self.denominators: list[str] = []
        # namespace URI per measure, kept internally for classification only
        self.numerator_ns: list[str] = []
        self.denominator_ns: list[str] = []

    # Kept so callers written against the single-measure model still work.
    @property
    def numerator(self) -> str:
        return self.numerators[0] if self.numerators else ""

    @property
    def denominator(self) -> str:
        return self.denominators[0] if self.denominators else ""

    def add(self, measure: str, denominator: bool = False, ns: str = "") -> None:
        if not measure:
            return
        (self.denominators if denominator else self.numerators).append(measure)
        (self.denominator_ns if denominator else self.numerator_ns).append(ns)

    @property
    def label(self) -> str:
        top = "*".join(self.numerators)
        return f"{top}/{'*'.join(self.denominators)}" if self.denominators else top

    def as_fields(self) -> dict[str, Any]:
        compound = len(self.numerators) > 1 or len(self.denominators) > 1
        return {
            "unit": self.label,
            "unit_numerator": self.numerator,
            "unit_denominator": self.denominator,
            "unit_numerators": ";".join(self.numerators),
            "unit_denominators": ";".join(self.denominators),
            # A compound unit is not per-share just because shares appear in
            # the denominator, so it is classified on its own terms.
            "value_type": ("other" if compound
                           else classify_value(self.label, self.numerator, self.denominator,
                                               self.numerator_ns[0] if self.numerator_ns else "",
                                               self.denominator_ns[0] if self.denominator_ns else "")),
        }


_EMPTY_UNIT = _Unit("")


# ================================================================ inline XBRL

class _InlineParser(HTMLParser):
    """
    Streaming reader for Inline XBRL.

    HTMLParser rather than an XML parser because real filings carry undeclared
    entities and stray markup that make strict XML parsing fail on documents
    browsers render fine. Tag and attribute names arrive lowercased.

    A non-numeric fact's raw_text is its value as Inline XBRL 1.1 defines it,
    with tags dropped and white space collapsed: its own text,
    then the text of each ix:continuation its continuedAt chain names, in chain
    order and joined with nothing between, leaving out text inside ix:exclude.
    A fact inside ix:exclude is still a fact and keeps its own text.
    """

    NUMERIC = {"ix:nonfraction", "nonfraction"}
    NON_NUMERIC = {"ix:nonnumeric", "nonnumeric"}
    CONTINUATION = {"ix:continuation", "continuation"}
    EXCLUDE = {"ix:exclude", "exclude"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.contexts: dict[str, _Context] = {}
        self.units: dict[str, _Unit] = {}
        self.facts: list[dict[str, Any]] = []
        self.namespaces: dict[str, str] = {}

        self._ctx: _Context | None = None
        self._unit: _Unit | None = None
        self._in_denominator = False
        self._in_segment = False
        self._text_target: str | None = None
        # The facts and ix:continuation elements that are open, outermost first, each as [the fact or continuation,
        # how deep the elements open inside it go, its text so far, how many ix:exclude elements keep text out of it,
        # the end tags that close it]. A fact can be inside another: every figure of a note is inside the note's text
        # block, and a block continued elsewhere often holds figures in its continuations.
        self._open: list[list[Any]] = []
        # Each open ix:exclude: the innermost element of _open it began in, and every element of _open it keeps text
        # out of. An exclude does not reach a fact or continuation that begins inside it.
        self._excluding: list[tuple[list[Any], list[list[Any]]]] = []
        self._continuations: dict[str, dict[str, str]] = {}
        self._buf: list[str] = []
        self._typed_xml: list[str] = []
        self._hidden_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        name = _local(tag)

        # Namespace declarations can appear on any element, not only <html>.
        # They are what turns a prefix into a taxonomy identity.
        for key, value in a.items():
            if key.startswith("xmlns:") and value:
                self.namespaces.setdefault(key[6:], value)

        if name == "hidden" and tag in ("ix:hidden", "hidden"):
            self._hidden_depth += 1

        if name == "context":
            self._ctx = _Context(a.get("id", ""))
        elif self._ctx is not None:
            if name in ("segment", "scenario"):
                self._in_segment = True
            elif name in ("explicitmember", "typedmember") and self._in_segment:
                self._text_target = f"{name}:{a.get('dimension', '')}"
                self._buf = []
                self._typed_xml = []
            elif self._text_target is not None and self._text_target.startswith("typedmember"):
                # The typed member's value sits in this child element; keep the
                # element itself too, since the element name carries meaning.
                rendered = " ".join(f'{k}="{v}"' for k, v in a.items())
                self._typed_xml.append(f"<{tag}{' ' + rendered if rendered else ''}>")
            elif name in ("startdate", "enddate", "instant"):
                self._text_target = name
                self._buf = []

        if name == "unit":
            self._unit = _Unit(a.get("id", ""))
        elif self._unit is not None:
            if name == "unitdenominator":
                self._in_denominator = True
            elif name == "measure":
                self._text_target = "measure"
                self._buf = []

        # An element that opens inside a fact is one level deeper in every fact that is open. A fact element is such an
        # element too, and it is also a fact of its own. The parser used to count the level and stop there, so a fact
        # inside another was never recorded: a note is tagged as one text block, and every figure in its tables is a
        # fact inside it. Chevron's 10-K gave 1,484 of its 3,146 tagged figures, and the corpus as a whole half of them.
        for held in self._open:
            held[1] += 1

        if tag in self.EXCLUDE:
            if self._open:
                for held in self._open:
                    held[3] += 1
                self._excluding.append((self._open[-1], list(self._open)))
        elif tag in self.CONTINUATION:
            self._open.append([{"id": a.get("id", ""), "continued_at": a.get("continuedat", "")}, 0, [], 0, self.CONTINUATION])
        elif tag in self.NUMERIC or tag in self.NON_NUMERIC:
            qname = a.get("name", "")
            prefix = _prefix(qname) or ""
            uri = self.namespaces.get(prefix, "")
            fact = {
                "qname": qname,
                "taxonomy": prefix,
                "namespace_uri": uri,
                "concept": qname.split(":", 1)[1] if ":" in qname else qname,
                "is_custom": is_custom_concept(qname, uri),
                "context_ref": a.get("contextref", ""),
                "unit_ref": a.get("unitref", ""),
                "scale": a.get("scale", ""),
                "sign": a.get("sign", ""),
                "decimals": a.get("decimals", ""),
                "format": a.get("format", ""),
                "xsi_nil": self._is_nil(a),
                "source_element_id": a.get("id", ""),
                "numeric": tag in self.NUMERIC,
                "is_hidden": self._hidden_depth > 0,
                # ix:nonFraction has no continuedAt in Inline XBRL 1.1: only a non-numeric fact is continued.
                "continued_at": "" if tag in self.NUMERIC else a.get("continuedat", ""),
            }
            # Listed where it opens, so that facts stay in the order the document has them: a text block, then the
            # figures inside it. It has no raw_text until it closes, and one that never closes is left out (close()).
            self.facts.append(fact)
            self._open.append([fact, 0, [], 0, self.NUMERIC | self.NON_NUMERIC])

    def _is_nil(self, attributes: dict[str, str]) -> bool:
        """Whether a fact carries nil="true" in the XML Schema instance namespace. The namespace its prefix is bound
        to decides (a prefix is an alias); the usual prefix alone decides only when it is unbound."""
        for key, value in attributes.items():
            prefix, _, local = key.rpartition(":")
            if local == "nil" and prefix and value.lower() == "true":
                namespace = self.namespaces.get(prefix, "")
                if namespace == XSI_NS or (not namespace and prefix == "xsi"):
                    return True
        return False

    def handle_data(self, data: str) -> None:
        # The text of a fact is all the text inside it, that of the facts inside it included, as it was before.
        for held in self._open:
            if not held[3]:
                held[2].append(data)
        if self._text_target is not None:
            self._buf.append(data)

    def _end_exclude(self) -> None:
        for held in self._excluding.pop()[1]:
            held[3] -= 1

    def handle_endtag(self, tag: str) -> None:
        name = _local(tag)

        if self._open:
            held = self._open[-1]
            record, depth, text, _, closers = held
            if depth == 0 and tag in closers:
                self._open.pop()
                # An exclude whose end tag never came ends with the element it began in, not at the end of the document.
                while self._excluding and self._excluding[-1][0] is held:
                    self._end_exclude()
                if closers is self.CONTINUATION:
                    self._continuations.setdefault(record["id"], {"text": "".join(text), "continued_at": record["continued_at"]})
                else:
                    record["raw_text"] = "".join(text)
            elif depth == 0:
                return                                    # an end tag with no start inside the fact: it closes nothing
            elif tag in self.EXCLUDE and self._excluding:
                self._end_exclude()
            for held in self._open:
                held[1] = max(0, held[1] - 1)
            return

        if self._text_target is not None:
            text = "".join(self._buf).strip()
            if name in ("startdate", "enddate", "instant") and self._ctx is not None:
                if name == "startdate":
                    self._ctx.start, self._ctx.period_type = text, "duration"
                elif name == "enddate":
                    self._ctx.end, self._ctx.period_type = text, "duration"
                else:
                    self._ctx.end, self._ctx.period_type = text, "instant"
                self._text_target = None
            elif name in ("explicitmember", "typedmember") and self._ctx is not None:
                kind, axis = self._text_target.split(":", 1)
                self._ctx.add(
                    axis,
                    text,
                    "typed" if kind == "typedmember" else "explicit",
                    "".join(self._typed_xml),
                )
                self._text_target = None
                self._typed_xml = []
            elif name == "measure" and self._unit is not None:
                self._unit.add(_measure_name(text, self.namespaces), self._in_denominator,
                               _measure_ns(text, self.namespaces))
                self._text_target = None
            elif self._text_target.startswith("typedmember"):
                self._typed_xml.append(f"{text}</{tag}>")
                return   # still inside the typed member; keep collecting
            self._buf = []

        if name in ("segment", "scenario"):
            self._in_segment = False
        elif name == "unitdenominator":
            self._in_denominator = False
        elif name == "context" and self._ctx is not None:
            self.contexts[self._ctx.id] = self._ctx
            self._ctx = None
        elif name == "unit" and self._unit is not None:
            self.units[self._unit.id] = self._unit
            self._unit = None
        elif name == "hidden" and self._hidden_depth:
            self._hidden_depth -= 1

    def close(self) -> None:
        super().close()
        # A fact whose end tag never came has no text to stand behind. It was never recorded before, and is not now.
        self.facts = [fact for fact in self.facts if "raw_text" in fact]
        # Chains are followed once the whole document is read, since a continuation may come before the fact it continues.
        # A link to an id no continuation has, or back into the chain, ends it.
        for fact in self.facts:
            parts, seen, link = [fact["raw_text"]], set(), fact["continued_at"]
            while link and link not in seen and link in self._continuations:
                seen.add(link)
                parts.append(self._continuations[link]["text"])
                link = self._continuations[link]["continued_at"]
            fact["raw_text"] = re.sub(r"\s+", " ", "".join(parts)).strip()
        self._open = []
        self._excluding = []


# ================================================================ assembly

# What transformation_status says on a route with no Inline markup to read.
_INSTANCE_STATUS = {
    "extracted_instance": "unavailable_extracted_instance",   # existed, applied by SEC
    "submitted_instance": "not_applicable_instance",          # never existed
}


def _assemble(raw_facts: Iterable[dict[str, Any]], contexts: dict[str, _Context],
              units: dict[str, _Unit], meta: dict[str, Any], route: str) -> list[dict[str, Any]]:
    source_type = "inline_xbrl_fact" if route == "inline_xbrl" else "xbrl_instance_fact"
    rows: list[dict[str, Any]] = []

    for source_order, f in enumerate(raw_facts):
        ctx = contexts.get(f.get("context_ref", ""))
        unit = units.get(f.get("unit_ref", ""), _EMPTY_UNIT)
        row: dict[str, Any] = {c: "" for c in FACT_COLUMNS}
        row.update(meta)
        row["source_order"] = source_order      # Stage 3: zero-based encounter position, pre-filter
        row.update(
            {
                "taxonomy": f["taxonomy"],
                "concept": f["concept"],
                "qname": f["qname"],
                "namespace_uri": f.get("namespace_uri", ""),
                "is_custom": f["is_custom"],
                "raw_text": f.get("raw_text", ""),
                "scale": f.get("scale", ""),
                "sign": f.get("sign", ""),
                "decimals": f.get("decimals", ""),
                "format": f.get("format", ""),
                "xsi_nil": f.get("xsi_nil", False),
                "source_element_id": f.get("source_element_id", ""),
                "is_hidden": f.get("is_hidden", False),
                "presentation_observed": f.get("presentation_observed", True),
                "extraction_route": route,
                "source_type": source_type,
                "confidence": "high",
            }
        )
        row.update(unit.as_fields())
        if ctx is not None:
            row.update(ctx.as_fields())

        # An ix:hidden fact is one the filer chose not to display. Its Inline
        # markup is fully observed, so scale, format and the transformation
        # status are real; what the reader saw is not, because SEC filings may
        # connect a hidden fact to different visible HTML through
        # -sec-ix-hidden, which this parser does not resolve. Reading the text
        # inside ix:hidden does not establish the visible presentation, so
        # display_value stays empty and presentation_observed is False, while
        # normalized_value carries the canonical value as for any other fact.
        if f.get("is_hidden") is True:
            row["presentation_observed"] = False

        if f.get("xsi_nil"):
            row["transformation_status"] = "nil"
            row["value_type"] = "nil"
        elif f.get("numeric", True):
            value, status = apply_transform(f.get("raw_text", ""), f.get("format", ""))
            row["transformation_status"] = status
            row["display_value"], row["normalized_value"] = scale_value(
                value, f.get("scale"), f.get("sign")
            )
            if status == "unsupported_format":
                # No transformation was applied, so there is no value this
                # parser will stand behind. The optimistic reading is exposed
                # as candidate_value only, and display/normalized stay blank so
                # a caller that ignores transformation_status gets nothing
                # rather than a wrong number.
                candidate = candidate_parse(f.get("raw_text", ""))
                row["candidate_value"] = "" if candidate is None else _tidy(candidate)
                row["confidence"] = "low"
            elif status == "failed":
                row["confidence"] = "low"
            elif f.get("is_hidden") is True:
                # Markup observed, presentation not: keep the real
                # transformation status, drop only the displayed value.
                row["display_value"] = ""
            elif not row["presentation_observed"]:
                # The value is canonical; the presentation is unobserved. A
                # reader of the filing saw "416,161" under a heading in
                # millions, and this route cannot see that. display_value
                # therefore stays empty rather than repeating the instance
                # value under a name that claims it was displayed. The
                # value itself is in normalized_value, unchanged.
                #
                # The status says which kind of instance this was, because
                # the two mean different things. An extracted instance was
                # generated from an Inline document whose transformations
                # SEC has already applied: they existed and are unavailable
                # here. A submitted instance was filed as canonical XBRL and
                # never had any: they are not applicable. Emitting the
                # extracted-instance status on a submitted instance
                # contradicted extraction_route on the same row.
                row["display_value"] = ""
                row["transformation_status"] = _INSTANCE_STATUS.get(
                    route, "unavailable_instance"
                )
        else:
            row["transformation_status"] = "not_numeric"
            row["value_type"] = "text"

        rows.append(row)

    return annotate_duplicates(rows)


def rounding_interval(value: Any, decimals: Any) -> tuple[Decimal, Decimal] | None:
    """
    The range of true values a reported figure could stand for.

    XBRL's decimals attribute states the precision the filer claims, so a fact
    is an interval rather than a point. 500 with decimals=-2 asserts a value
    somewhere in [450, 550]. None means the precision is unstated and the
    figure can only be compared exactly.
    """
    if value in ("", None):
        return None
    try:
        v = Decimal(str(value))
    except InvalidOperation:
        return None

    d = str(decimals).strip()
    if d in ("", "None"):
        return None
    if d.upper() == "INF":
        return v, v
    try:
        half = Decimal(10) ** -int(d) / 2
    except (ValueError, InvalidOperation):
        return None
    return v - half, v + half


def duplicate_status(group: list[dict[str, Any]]) -> str:
    """
    Classify a group of facts that share concept, context, unit and period.

    Equality of the printed number is the wrong test. Two facts reported to
    different precision are consistent when their rounding intervals overlap,
    which is exactly the case SEC's XBRL guide describes: 500 at decimals=-2
    and 550 at decimals=-1 are consistent, not contradictory. Treating them as
    a conflict produces alarming manifest warnings on perfectly valid filings.
    """
    if len(group) == 1:
        return "unique"

    values = {str(r.get("normalized_value", "")) for r in group}
    if len(values) == 1:
        return "consistent_exact"

    intervals = [rounding_interval(r.get("normalized_value"), r.get("decimals")) for r in group]
    if any(i is None for i in intervals):
        return "conflicting_duplicate"

    lower = max(i[0] for i in intervals)   # type: ignore[index]
    upper = min(i[1] for i in intervals)   # type: ignore[index]
    return "consistent_with_rounding" if lower <= upper else "conflicting_duplicate"


def annotate_duplicates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Flag facts sharing a concept, context, unit and period. Nothing is removed.

    Duplicates are usually benign, for instance a hidden fact repeating a
    visible one. A conflicting pair is a genuine signal that the filing or the
    parse is ambiguous, and the analysing layer should see that rather than
    receive a silently chosen winner.

    Statuses: unique, consistent_exact, consistent_with_rounding,
    conflicting_duplicate.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = hashlib.sha1(
            "|".join(
                str(row.get(k, "")) for k in
                ("qname", "context_id", "unit", "period_start", "period_end", "dimensions")
            ).encode()
        ).hexdigest()[:12]
        row["fact_key"] = key
        groups.setdefault(key, []).append(row)

    for group in groups.values():
        status = duplicate_status(group)
        for row in group:
            row["duplicate_count"] = len(group)
            row["duplicate_status"] = status
    # v2.32, Stage 1b: every fact row on every route passes through here with
    # its five status inputs final, so the additive column is assigned once.
    for row in rows:
        row["status"] = status_module.xbrl_status(row)
        # Stage 3: identity of this occurrence in this document; element id when the
        # source gives one, encounter position otherwise. Route is not an input.
        row["evidence_id"] = _ev.evidence_id("xbrl_fact_v1", _ev.xbrl_identity(row))
    return rows


def parse_inline_xbrl(html: str, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Extract every ix: fact from an Inline XBRL document."""
    parser = _InlineParser()
    parser.feed(html)
    parser.close()
    if not parser.facts:
        raise LinkgraphError("No Inline XBRL facts found in this document")
    return _assemble(parser.facts, parser.contexts, parser.units, meta or {}, "inline_xbrl")


# ================================================================ XML instance

def parse_xbrl_instance(xml: str, meta: dict[str, Any] | None = None,
                        route: str = "xbrl_instance") -> list[dict[str, Any]]:
    """
    Extract facts from an XBRL instance document.

    Values here are canonical lexical XBRL: transformations have already been
    applied, by the filer or by SEC when producing the extracted instance, so
    there is no format to interpret and no scale to unwind.
    """
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise LinkgraphError(f"Instance document is not well-formed XML: {exc}") from exc

    nsmap = _namespaces(xml)
    prefixes = {uri: prefix for prefix, uri in nsmap.items()}
    contexts: dict[str, _Context] = {}
    units: dict[str, _Unit] = {}
    raw_facts: list[dict[str, Any]] = []

    for el in root:
        tag = _local(el.tag)
        if tag == "context":
            ctx = _Context(el.get("id", ""))
            for node in el.iter():
                nt = _local(node.tag)
                text = (node.text or "").strip()
                if nt == "startdate":
                    ctx.start, ctx.period_type = text, "duration"
                elif nt == "enddate":
                    ctx.end, ctx.period_type = text, "duration"
                elif nt == "instant":
                    ctx.end, ctx.period_type = text, "instant"
                elif nt == "explicitmember":
                    ctx.add(node.get("dimension", ""), text, "explicit")
                elif nt == "typedmember":
                    value, inner = _typed_member(node)
                    ctx.add(node.get("dimension", ""), value, "typed", inner)
            contexts[ctx.id] = ctx
        elif tag == "unit":
            unit = _Unit(el.get("id", ""))
            denominators = {
                id(m) for d in el.iter() if _local(d.tag) == "unitdenominator" for m in d.iter()
            }
            for node in el.iter():
                if _local(node.tag) != "measure":
                    continue
                unit.add(_measure_name(node.text or "", nsmap), id(node) in denominators,
                         _measure_ns(node.text or "", nsmap))
            units[unit.id] = unit
        elif el.get("contextRef"):
            uri = el.tag.split("}", 1)[0].lstrip("{") if "}" in el.tag else ""
            original = el.tag.split("}", 1)[1] if "}" in el.tag else el.tag
            prefix = prefixes.get(uri, "")
            qname = f"{prefix}:{original}" if prefix else original
            nil = (el.get(f"{{{XSI_NS}}}nil") or "").lower() == "true"
            raw_facts.append(
                {
                    "qname": qname,
                    "taxonomy": prefix,
                    "namespace_uri": uri,
                    "concept": original,
                    "is_custom": is_custom_concept(qname, uri),
                    "context_ref": el.get("contextRef", ""),
                    "unit_ref": el.get("unitRef", ""),
                    "scale": "",   # already absolute
                    "sign": "",
                    "format": "",  # already transformed
                    "xsi_nil": nil,
                    "decimals": el.get("decimals", ""),
                    "source_element_id": el.get("id", ""),
                    "raw_text": (el.text or "").strip(),
                    "numeric": bool(el.get("unitRef")),
                    # The extracted instance carries facts, contexts and
                    # units. It does not carry how the Inline document
                    # presented them: whether a fact sat in ix:hidden, what
                    # scale or format it declared, what text the reader saw.
                    # Those are unknown here, not absent, and must not be
                    # reported as if they had been observed.
                    "is_hidden": "",
                    "presentation_observed": False,
                }
            )

    if not raw_facts:
        raise LinkgraphError("No facts found in instance document")
    return _assemble(raw_facts, contexts, units, meta or {}, route)


def _namespaces(xml: str) -> dict[str, str]:
    """
    Collect prefix to URI bindings using the XML parser, not a regex.

    The regex this replaces matched only double-quoted declarations, so a
    perfectly legal document using single quotes lost every prefix: concepts
    then came out unqualified and every customness test silently defaulted.
    iterparse reports bindings the way the document actually declares them,
    including ones introduced part-way down the tree.
    """
    out: dict[str, str] = {}
    try:
        for _, (prefix, uri) in ET.iterparse(io.StringIO(xml), events=("start-ns",)):
            if prefix:
                out.setdefault(prefix, uri)
    except ET.ParseError:
        # Fall back to the cheap scan rather than failing the whole parse.
        for prefix, uri in re.findall(
            r"""xmlns:([A-Za-z0-9_.-]+)\s*=\s*["']([^"']+)["']""", xml[:20000]
        ):
            out.setdefault(prefix, uri)
    return out


def _typed_member(node: ET.Element) -> tuple[str, str]:
    """
    Read a typed dimension's value out of its child element.

    A typedMember's own text is nearly always whitespace: the value lives in
    the filer-declared child, for example
    <xbrldi:typedMember dimension="ex:Axis"><ex:Store>Retail</ex:Store></...>.
    Reading node.text loses it entirely, which is how a typed dimension ends up
    looking like an axis with a blank member.
    """
    children = list(node)
    if not children:
        return (node.text or "").strip(), ""

    values = [(c.text or "").strip() for c in children if (c.text or "").strip()]
    inner = "".join(
        ET.tostring(c, encoding="unicode").strip() for c in children
    )
    return ";".join(values), inner


# ================================================================ routing

LINKBASE_SUFFIXES = ("_cal.xml", "_def.xml", "_lab.xml", "_pre.xml", "_ref.xml")
NON_INSTANCE_NAMES = ("filingsummary.xml", "metalinks.json")
_RENDERED_XML = re.compile(r"^r\d+\.xml$", re.IGNORECASE)
_INSTANCE_ROOT = re.compile(r"<(?:[A-Za-z0-9_.-]+:)?xbrl[\s>]", re.IGNORECASE)


def is_instance_xml(text: str) -> bool:
    """
    True when a document's root element really is an XBRL instance.

    The root is checked with the XML parser, stopping at the first start event
    so a large instance is not fully parsed just to identify it. The regex
    remains only as a fallback for documents malformed enough that the parser
    rejects them outright, where a name-based guess is better than nothing.
    """
    try:
        for _, element in ET.iterparse(io.StringIO(text), events=("start",)):
            return _local(element.tag) == "xbrl"
    except ET.ParseError:
        pass
    return bool(_INSTANCE_ROOT.search(text[:8000]))


def instance_candidates(files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Rank the XML files in a filing folder by how likely they are the instance.

    SEC's extracted instance always ends _htm.xml, so it goes first. Older
    filings submitted their own instance as EX-101.INS under an ordinary name
    such as aapl-20180929.xml. The previous version matched only _htm.xml, so
    those filings fell through to Inline parsing on documents that contain no
    Inline markup at all. Linkbases share the same naming stem and are excluded
    by suffix, and R#.xml rendering artefacts by pattern.

    Within the submitted group, files EDGAR labels as the instance exhibit come
    first, since the type is better evidence than the name.
    """
    extracted, submitted = [], []
    for f in files:
        low = f["name"].lower()
        if not low.endswith(".xml"):
            continue
        if low.endswith(LINKBASE_SUFFIXES) or low in NON_INSTANCE_NAMES:
            continue
        if _RENDERED_XML.match(low):
            continue
        (extracted if low.endswith("_htm.xml") else submitted).append(f)

    submitted.sort(key=lambda f: "ins" not in str(f.get("type", "")).lower())
    return extracted + submitted


def find_instance_document(cik: str, accession: str, filing: dict[str, Any] | None = None,
                           max_probes: int = 0) -> dict[str, str]:
    """
    Pick the document carrying the facts, verifying the root before trusting a name.

    Every plausible candidate is probed. max_probes=0 means no cap, which is
    the default: candidates are already filtered to XML files that are not
    linkbases or rendering artefacts, they are ranked with the extracted
    instance first and EX-101.INS next, and each probe is cached. A cap only
    ever converts a findable instance into a silent downgrade to scraping the
    primary HTML. Pass a positive value to bound the probing explicitly.
    """
    base = filing_base_url(cik, accession)
    files = filing_directory(cik, accession)

    candidates = instance_candidates(files)
    for candidate in (candidates[:max_probes] if max_probes > 0 else candidates):
        try:
            text = http_get(candidate["url"]).decode("utf-8", errors="replace")
        except LinkgraphError:
            continue
        if is_instance_xml(text):
            kind = ("extracted_instance" if candidate["name"].lower().endswith("_htm.xml")
                    else "submitted_instance")
            return {"name": candidate["name"], "url": candidate["url"], "kind": kind}

    primary = (filing or {}).get("primary_document", "")
    if primary:
        return {"name": primary, "url": f"{base}/{primary}", "kind": "inline"}
    for f in files:
        if f["name"].lower().endswith(".htm"):
            return {"name": f["name"], "url": f["url"], "kind": "inline"}
    raise LinkgraphError(f"No XBRL instance or Inline XBRL document found in {accession}")


def filing_facts_with_source(cik: str, accession: str, filing: dict[str, Any] | None = None,
                             entity: dict[str, Any] | None = None
                             ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """
    A filing's facts, with the identity of the one document that was parsed to
    produce them: {role, name, url, sha256, bytes}. `role` is "instance" for the
    extracted or submitted instance and "inline" for the primary Inline XBRL
    document.
    """
    doc = find_instance_document(cik, accession, filing)
    raw = http_get(doc["url"])
    text = raw.decode("utf-8", errors="replace")
    source = {"role": "instance" if doc["kind"] in ("extracted_instance", "submitted_instance") else "inline",
              "name": doc["name"], "url": doc["url"], "sha256": sha256(raw), "bytes": len(raw)}

    meta: dict[str, Any] = {
        "cik": cik,
        "accession": accession,
        "company_name": (entity or {}).get("company_name", ""),
        "ticker": (entity or {}).get("ticker", ""),
        "form": (filing or {}).get("form", ""),
        "filing_date": (filing or {}).get("filing_date", ""),
        "report_date": (filing or {}).get("report_date", ""),
        "source_document": doc["name"],
        "source_url": doc["url"],
        "retrieved_at": now_iso(),
        "source_sha256": sha256(raw),
    }

    if doc["kind"] in ("extracted_instance", "submitted_instance"):
        return parse_xbrl_instance(text, meta, route=doc["kind"]), source
    try:
        return parse_inline_xbrl(text, meta), source
    except LinkgraphError:
        return parse_xbrl_instance(text, meta), source
