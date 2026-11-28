"""Save the SEC submission histories the resolution sheet needs, in the form and place resolve_semis keeps them.

    python3 -m linkgraph.annotation.fetch_histories --list [--outside]     # offline
    python3 -m linkgraph.annotation.fetch_histories --fetch [--outside]    # needs SEC_USER_AGENT

A saved history is the body of https://data.sec.gov/submissions/CIK<10 digits>.json as SEC sends it (resolve_semis
.SUBMISSIONS_URL), saved as sec_names/submissions/CIK<10 digits>.json under linkgraph/annotation (resolve_semis.NAMES). The
resolver reads it to date a registrant's names, and treats a candidate without one as in use on every date. resolve_semis
--fetch saves histories for the names in semis_links.json only, so eval_sheets will not draw the resolution sheet, which
takes its names from semis_all_links.json, while a candidate of one has none.

Candidates are found as eval_sheets finds them: for each name (eval_sheets.all_mentions), the registrants that went by it
among today's tickers, the corpus and the past registrants (resolve_semis._candidate_names over past_registrants). Every
name in the links file counts, judged or not, so any sample the sheet draws is covered. --outside adds the registrants
outside that pool that went by one of the names, as resolve_semis --fetch does for its own names. Their histories decide
whether they are past registrants, so saving them can change the resolver's answers. A registrant outside the pool never
blocks the draw, since without a history it is not a candidate.

Fetches go through linkgraph/sources/sec/transport.py: sec.gov only, throttled, with the SEC_USER_AGENT contact. A saved
history is never overwritten. A body that is not a JSON object with a "filings" record, or that names another CIK, is not
saved. The command reports what it saved and what failed, and exits 1 if anything failed."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict
from pathlib import Path

from ..core.errors import LinkgraphError
from ..sources.sec import transport
from . import resolve_semis
from .eval_sheets import LINKS, all_mentions


def history_path(cik: str) -> Path:
    # Read at call time, so a test that points resolve_semis.NAMES elsewhere writes there.
    return resolve_semis.NAMES / "submissions" / f"CIK{cik}.json"


def names_in(links_path: Path) -> dict[tuple[str, ...], str]:
    """Each name's matching key in the links file, with its commonest spelling."""
    found = all_mentions(json.loads(links_path.read_text(encoding="utf-8")))
    out: dict[tuple[str, ...], str] = {}
    for key, entry in sorted(found.items()):
        out.setdefault(resolve_semis._matchable(key), entry["variants"].most_common(1)[0][0])
    return out


def registrants(keys: set[tuple[str, ...]]) -> tuple[dict[str, set[tuple[str, ...]]], dict[str, set[tuple[str, ...]]]]:
    """The candidates of these names and, apart, the registrants outside the candidate pool that went by one, each with the
    names it went by."""
    pool = resolve_semis._pool()
    past = resolve_semis.past_registrants(pool)
    candidates: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for key, ciks in resolve_semis._candidate_names(past).items():
        if key in keys:
            for cik in ciks:
                candidates[cik].add(key)
    outside: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    universe = pool | past
    for key, ciks in resolve_semis._sec_names(lambda cik, key: key in keys and cik not in universe).items():
        for cik in ciks:
            outside[cik].add(key)
    return dict(candidates), dict(outside)


def without_history(found: dict[str, set[tuple[str, ...]]]) -> list[str]:
    return sorted(cik for cik in found if not history_path(cik).exists())


def save(cik: str) -> Path:
    """Fetch one history and save it, never over a saved one.

    Raises:
        FileExistsError: a history is already saved for the CIK.
        LinkgraphError: the transport could not fetch it.
        ValueError: the body is not this registrant's submission history.
    """
    path = history_path(cik)
    if path.exists():
        raise FileExistsError(f"{path} is already saved")
    raw = transport.http_get(resolve_semis.SUBMISSIONS_URL.format(cik=cik))
    body = json.loads(raw.decode("utf-8"))
    if not isinstance(body, dict) or not isinstance(body.get("filings"), dict):
        raise ValueError("the body is not a submission history")
    if str(body.get("cik", cik)).lstrip("0") != cik.lstrip("0"):
        raise ValueError(f"the body is the history of CIK {body.get('cik')}")
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(raw)
    try:
        # A hard link is created only where no file exists, so a history saved meanwhile is never replaced.
        os.link(partial, path)
    finally:
        partial.unlink()
    return path


def _listing(ciks: list[str], found: dict[str, set[tuple[str, ...]]], spelled: dict[tuple[str, ...], str]) -> list[str]:
    return [f"  {cik}  {'; '.join(sorted(spelled[k] for k in found[cik]))}" for cik in ciks]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="list the registrants without a saved history; offline")
    mode.add_argument("--fetch", action="store_true", help="fetch and save their histories; needs SEC_USER_AGENT")
    parser.add_argument("--outside", action="store_true",
                        help="also the registrants outside the candidate pool that went by a name, as resolve_semis --fetch does")
    parser.add_argument("--links", type=Path, help=f"the links file whose names are resolved (default {LINKS})")
    args = parser.parse_args(argv)
    links_path = args.links or resolve_semis.ROOT / LINKS
    for needed in (links_path, resolve_semis.NAMES / "cik-lookup-data.txt", resolve_semis.NAMES / "company_tickers.json"):
        if not needed.exists():
            print(f"{needed} does not exist; run resolve_semis --fetch (SEC's name lists) and corpus_links first.")
            return 1
    spelled = names_in(links_path)
    candidates, outside = registrants(set(spelled))
    missing, outside_missing = without_history(candidates), without_history(outside)
    names_missing = {k for cik in missing for k in candidates[cik]}
    print(f"{len(spelled)} names in {links_path.name}; {len(candidates)} candidate registrant(s), {len(missing)} without a saved "
          f"history, for {len(names_missing)} name(s).")
    print(f"{len(outside)} registrant(s) outside the candidate pool went by one of the names, {len(outside_missing)} without a "
          f"saved history{'' if args.outside else ' (included only with --outside)'}.")
    wanted = missing + (outside_missing if args.outside else [])
    if args.list:
        if missing:
            print("Candidates without a history:", *_listing(missing, candidates, spelled), sep="\n")
        if args.outside and outside_missing:
            print("Outside the pool, without a history:", *_listing(outside_missing, outside, spelled), sep="\n")
        return 0
    if not wanted:
        print("Nothing to fetch.")
        return 0
    if "@" not in os.environ.get("SEC_USER_AGENT", ""):
        print('--fetch needs SEC_USER_AGENT, a name and contact email SEC asks for: export SEC_USER_AGENT="Your Name you@example.com"')
        return 1
    saved, kept, failed = [], [], []
    for cik in wanted:
        try:
            path = save(cik)
        except FileExistsError:
            kept.append(cik)
            continue
        except (LinkgraphError, ValueError) as error:
            failed.append(f"{cik}: {error}")
            print(f"failed {cik}: {error}", flush=True)
            continue
        saved.append(cik)
        print(f"saved {path.name}", flush=True)
    print(f"Saved {len(saved)} of {len(wanted)} histories to {resolve_semis.NAMES / 'submissions'}; "
          f"{len(kept)} saved meanwhile and left as they are; {len(failed)} failed.")
    for line in failed:
        print(f"  failed {line}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
