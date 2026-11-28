"""Compare two links files of one corpus, as `annotation.corpus_links` writes them: the links lost and gained, by source.

A link is the same in both when its filing, source, counterparty, role and quote are, with whitespace set aside. This
reads the two files and nothing else, so it can compare the links of any two versions of the pipeline.

    python -m linkgraph.benchmarks.parsing.link_report --old old_links.json --new new_links.json --out report.json
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Mapping, Sequence


def _squeezed(text: Any) -> str:
    return "".join(str(text or "").split())


def _key(link: Mapping[str, Any], with_quote: bool) -> tuple[str, ...]:
    key = (str(link.get("source", "")), _squeezed(link.get("counterparty")), str(link.get("role", "")))
    return (*key, _squeezed(link.get("quote"))) if with_quote else key


def compare(old: Mapping[str, Any], new: Mapping[str, Any]) -> dict[str, Any]:
    by_source: dict[str, Counter[str]] = {}
    filings = {"same": 0, "different": 0, "only_old": 0, "only_new": 0}
    examples: dict[str, list[dict[str, Any]]] = {}
    for slot in sorted(set(old) | set(new)):
        if slot not in new or slot not in old:
            filings["only_old" if slot in old else "only_new"] += 1
            continue
        before, after = old[slot].get("links", []), new[slot].get("links", [])
        different = False
        for with_quote, lost_name, gained_name in ((True, "lost", "gained"), (False, "counterparties_lost", "counterparties_gained")):
            had, has = Counter(_key(link, with_quote) for link in before), Counter(_key(link, with_quote) for link in after)
            for name, counted in (("old", had), ("new", has), ("same", had & has), (lost_name, had - has), (gained_name, has - had)):
                if not with_quote and name in {"old", "new", "same"}:
                    continue
                for key, count in counted.items():
                    by_source.setdefault(key[0], Counter())[name] += count
            if with_quote:
                different = had != has
                for name, counted in (("lost", had - has), ("gained", has - had)):
                    for key in list(counted)[:3]:
                        listed = examples.setdefault(f"{key[0]}_{name}", [])
                        if len(listed) < 12:
                            listed.append({"slot": slot, "counterparty": key[1], "quote": key[3][:120]})
        filings["different" if different else "same"] += 1
    return {"filings": filings, "by_source": {source: dict(sorted(counts.items())) for source, counts in sorted(by_source.items())},
            "examples": examples}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare two links files of one corpus.")
    parser.add_argument("--old", required=True, type=Path)
    parser.add_argument("--new", required=True, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    report = compare(json.loads(args.old.read_text()), json.loads(args.new.read_text()))
    if args.out:
        args.out.write_text(json.dumps(report, indent=1))
    print(json.dumps({key: report[key] for key in ("filings", "by_source")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
