"""Write an anchor file from tickers, looked up in SEC's saved company_tickers.json.

    python -m linkgraph.annotation.anchors_from_tickers F GM TSLA --out cars.json [--role maker] [--fetch]

Each ticker becomes {"key", "role", "cik", "expected_name"} as fetch_semis.load_anchors reads it: the key is the ticker in
lowercase with each run of other characters made one underscore (BRK-B is brk_b), the CIK is padded to 10 digits, and the
expected name is SEC's title. SEC's list holds only today's tickers, so a ticker that has since moved to another
registrant names the new one; the anchor survey shows each registrant's 10-K history to check that against.

Nothing is written unless every ticker is found, no two name the same registrant, and the keys pass the same checks as a
fetch (fetch_semis.check_keys), so an anchor file that is written can be fetched. The ticker list is the one resolve_semis
--fetch saves; --fetch saves it here instead, which needs SEC_USER_AGENT."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..core.errors import LinkgraphError
from ..core.files import write_atomically
from .fetch_semis import Anchor, check_keys, load_anchors

ROOT = Path(__file__).resolve().parent
TICKERS = ROOT / "sec_names" / "company_tickers.json"
DEFAULT_ROLE = "company"
NOT_KEY = re.compile(r"[^a-z0-9]+")


def anchor_key(ticker: str) -> str:
    return NOT_KEY.sub("_", ticker.lower()).strip("_")


def anchors_for(tickers: Sequence[str], listed: Mapping[str, Any], role: str = DEFAULT_ROLE) -> tuple[Anchor, ...]:
    """The anchors of `tickers`, in the order given, from SEC's ticker list as saved (index to cik_str, ticker, title).

    Raises:
        LinkgraphError: a ticker is not listed, two tickers clean to one key, or two name one registrant.
    """
    by_ticker = {str(row["ticker"]).upper(): row for row in listed.values()}
    wanted = list(dict.fromkeys(t.strip().upper() for t in tickers if t.strip()))
    if missing := [t for t in wanted if t not in by_ticker]:
        raise LinkgraphError(f"not in SEC's ticker list: {', '.join(missing)}; check the spelling, or the ticker may have "
                             "changed or been delisted")
    anchors = [Anchor(anchor_key(t), role, str(by_ticker[t]["cik_str"]).zfill(10), str(by_ticker[t]["title"]).strip())
               for t in wanted]
    for field, what in (("key", "key"), ("cik", "registrant")):
        seen: dict[str, str] = {}
        for ticker, anchor in zip(wanted, anchors):
            value = getattr(anchor, field)
            if value in seen:
                raise LinkgraphError(f"{seen[value]} and {ticker} give the same {what} ({value}); keep one of them")
            seen[value] = ticker
    if bad := [t for t, a in zip(wanted, anchors) if not a.key]:
        raise LinkgraphError(f"no letters or digits to make a key from: {', '.join(bad)}")
    return tuple(anchors)


def read_listed(path: Path | None = None) -> Mapping[str, Any]:
    path = path or TICKERS
    if not path.is_file():
        raise LinkgraphError(f"{path} is not saved yet: run python -m linkgraph.annotation.resolve_semis --fetch, or this "
                             "command with --fetch (both need SEC_USER_AGENT)")
    return json.loads(path.read_text(encoding="utf-8"))


def write_anchor_file(out: Path, anchors: tuple[Anchor, ...], root: Path | None = None) -> None:
    """Write the file only once its keys clash with no other registrant's, and keep it only if it reads back as written."""
    check_keys(anchors, {"slots": {}}, root or ROOT)
    rows = [{"key": a.key, "role": a.role, "cik": a.cik, "expected_name": a.expected_name} for a in anchors]
    write_atomically(out, (json.dumps({"anchors": rows}, indent=1) + "\n").encode())
    if load_anchors(out) != anchors:
        out.unlink()
        raise LinkgraphError(f"{out} did not read back as written, so it was removed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tickers", nargs="+", metavar="TICKER")
    parser.add_argument("--out", type=Path, required=True, help="the anchor file to write; an existing one is never replaced")
    parser.add_argument("--role", default=DEFAULT_ROLE, help="the role of every anchor (default: %(default)s)")
    parser.add_argument("--fetch", action="store_true", help=f"save SEC's ticker list to {TICKERS} first; needs SEC_USER_AGENT")
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error(f"{args.out} exists; move it away or choose another --out")
    if not args.role.strip():
        parser.error("--role must not be empty")
    try:
        if args.fetch:
            from ..sources.sec import transport
            from .resolve_semis import TICKERS_URL
            write_atomically(TICKERS, transport.http_get(TICKERS_URL, use_cache=False))
        anchors = anchors_for(args.tickers, read_listed(), args.role.strip())
        write_anchor_file(args.out, anchors)
    except LinkgraphError as exc:
        print(f"Nothing written. {exc}", file=sys.stderr)
        return 1
    for ticker, anchor in zip(dict.fromkeys(t.strip().upper() for t in args.tickers if t.strip()), anchors):
        print(f"{ticker:8} {anchor.key:12} {anchor.cik} {anchor.expected_name}")
    print(f"{len(anchors)} anchor(s) written to {args.out}. The runbook's survey checks each against EDGAR before any fetch.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
