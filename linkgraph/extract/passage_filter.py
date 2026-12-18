"""Which routed passages are worth a model's reading: those that can hold a link. Nothing in it is a list kept by hand.

    python -m linkgraph.extract.passage_filter --db GRAPH [--fit-seed N] [--test-seed N] [--companies 8] [--out FILE]

A passage is kept when either holds:

- **It names a known company.** A name SEC lists for a company with a ticker today, or one that any filing public before
  this one gave as a counterparty in the graph, appears in the passage written with capitals or digits. The capitals are
  how English writes a name, so a counterparty the model once gave as "customers" never matches running text. The names
  grow with SEC's list and with the graph.
- **It states a figure and reads like an unnamed counterparty.** The passage holds a digit, and its words are close (TF-IDF
  cosine to the centroid) to the passages behind earlier links to an unnamed counterparty with a figure, such as "one
  customer accounted for 14% of revenue". The cutoff is chosen on a sample read in full, as the lowest score that still
  keeps `COVERAGE` of those links, so no number here is tuned by hand.

The command fits the filter on one seeded sample of companies, read in full from `model_arm`'s cache, and measures it on a
second, disjoint one: the shadow check the plan runs on each wave. It reads only cached answers and asks no model. Kept
here and not in `model_arm`, so the extraction's cache keys and code tags do not change."""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from ..reference.names import words
from . import llm_arm, model_arm

MAX_NAME_WORDS = 6
COVERAGE = 0.99                 # the share of figure-bearing unnamed links in the fitting sample the cutoff must keep
_PUNCTUATION = ".,;:()\"'“”‘’$%"
_OPENING = "(\"'“‘"

Name = tuple[str, ...]


def text_words(text: str) -> list[str]:
    return [w for w in (raw.strip(_PUNCTUATION) for raw in text.casefold().split()) if w]


def capitalised_names(text: str, longest: int = MAX_NAME_WORDS) -> set[Name]:
    """Every run of up to `longest` of the passage's words, normalised as names are, whose words were all written with a
    capital or a digit."""
    seq: list[tuple[str, bool]] = []
    for raw in text.split():
        first = raw.lstrip(_OPENING)[:1]
        written = first.isupper() or first.isdigit()
        seq += [(part, written) for part in words(raw + " x")[:-1]]
    found: set[Name] = set()
    for i in range(len(seq)):
        for n in range(1, longest + 1):
            window = seq[i:i + n]
            if len(window) < n or not all(written for _, written in window):
                break
            found.add(tuple(part for part, _ in window))
    return found


def sec_names(tickers: Path) -> set[Name]:
    """The names of the companies with a ticker today, from SEC's company_tickers.json."""
    return {w for entry in json.loads(tickers.read_text(encoding="utf-8")).values() if (w := words(entry["title"]))}


def graph_names(db: sqlite3.Connection) -> dict[Name, str]:
    """Each counterparty name the graph's filings gave outside ownership, with the earliest time it was public."""
    first: dict[Name, str] = {}
    rows = db.execute("SELECT a.raw_counterparty, d.available_at FROM assertions a JOIN documents d ON d.id = a.document_id "
                      "JOIN relationships r ON r.id = a.relationship_id WHERE r.type != 'owns' AND a.raw_counterparty IS NOT NULL")
    for raw, available in rows:
        name = words(raw)
        if name and (name not in first or available < first[name]):
            first[name] = available
    return first


@dataclass
class KnownNames:
    listed: set[Name]
    first_public: Mapping[Name, str]
    _by_date: dict[str, set[Name]] = field(default_factory=dict)

    def before(self, day: str) -> set[Name]:
        """The names known on `day`: SEC's list and the graph's names public on an earlier day."""
        if day not in self._by_date:
            self._by_date[day] = self.listed | {n for n, at in self.first_public.items() if at[:10] < day}
        return self._by_date[day]


@dataclass(frozen=True)
class Similarity:
    idf: Mapping[str, float]
    unseen: float                       # the weight of a word the fitting passages never used
    centroid: Mapping[str, float]

    def vector(self, text: str) -> dict[str, float]:
        counts = Counter(text_words(text))
        v = {w: c * self.idf.get(w, self.unseen) for w, c in counts.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    def score(self, text: str) -> float:
        return sum(x * self.centroid.get(w, 0.0) for w, x in self.vector(text).items())

    @classmethod
    def fit(cls, texts: Sequence[str], examples: Sequence[bool]) -> Similarity:
        """Word weights from all `texts`; the centroid of those marked in `examples`."""
        df = Counter(w for text in texts for w in set(text_words(text)))
        total = max(len(texts), 1)
        model = cls({w: math.log(total / c) for w, c in df.items()}, math.log(total), {})
        acc: dict[str, float] = defaultdict(float)
        for text, example in zip(texts, examples):
            if example:
                for w, x in model.vector(text).items():
                    acc[w] += x
        norm = math.sqrt(sum(x * x for x in acc.values())) or 1.0
        return cls(model.idf, model.unseen, {w: x / norm for w, x in acc.items()})


@dataclass
class PassageFilter:
    names: KnownNames
    similarity: Similarity
    cutoff: float

    def reason(self, text: str, day: str) -> str | None:
        """"name", "similar", or None for a passage to leave unread."""
        if capitalised_names(text) & self.names.before(day):
            return "name"
        if any(c.isdigit() for c in text) and self.similarity.score(text) >= self.cutoff:
            return "similar"
        return None


@dataclass(frozen=True)
class Read:
    """One routed passage of a sampled filing and what the full extraction found in it."""
    filing: tuple[str, str]             # (anchor, filing day)
    text: str
    tokens: int
    links: tuple[tuple[str, str, str], ...]     # (counterparty, role, exposure)


def unnamed_with_figure(link: tuple[str, str, str]) -> bool:
    return link[0] == llm_arm.UNNAMED and any(c.isdigit() for c in link[2])


def named(link: tuple[str, str, str]) -> bool:
    # A counterparty the model gave in lower case ("customers") is not a company, so it is not counted.
    return link[0] != llm_arm.UNNAMED and link[0][:1].isupper()


def choose_cutoff(reads: Sequence[Read], names: KnownNames, similarity: Similarity, coverage: float = COVERAGE) -> float:
    """The highest cutoff at which the filter keeps `coverage` of the figure-bearing unnamed links of the sample, counted
    once per filing and kept if any passage giving it is kept."""
    best: dict[tuple[tuple[str, str], str], float] = {}
    for read in reads:
        keys = [(read.filing, link[2].casefold()) for link in read.links if unnamed_with_figure(link)]
        if not keys:
            continue
        if capitalised_names(read.text) & names.before(read.filing[1]):
            score = math.inf
        elif any(c.isdigit() for c in read.text):
            score = similarity.score(read.text)
        else:
            score = -math.inf
        for key in keys:
            best[key] = max(best.get(key, -math.inf), score)
    if not best:
        return math.inf
    ranked = sorted(best.values(), reverse=True)
    return ranked[min(len(ranked), math.ceil(coverage * len(ranked))) - 1]


def measure(reads: Iterable[Read], keep: PassageFilter) -> dict[str, Any]:
    """Tokens kept, and links kept per filing, of a sample read in full."""
    tokens: Counter[str] = Counter()
    found: dict[str, dict[tuple[str, str], set[str]]] = {"named": defaultdict(set), "figure": defaultdict(set)}
    kept: dict[str, dict[tuple[str, str], set[str]]] = {"named": defaultdict(set), "figure": defaultdict(set)}
    missed: Counter[str] = Counter()
    for read in reads:
        why = keep.reason(read.text, read.filing[1])
        tokens["all"] += read.tokens
        tokens[why or "left unread"] += read.tokens
        for link in read.links:
            kind = "named" if named(link) else "figure" if unnamed_with_figure(link) else None
            if kind:
                key = link[0].casefold() if kind == "named" else link[2].casefold()
                found[kind][read.filing].add(key)
                if why:
                    kept[kind][read.filing].add(key)
    for filing, links in found["named"].items():
        missed.update(links - kept["named"][filing])

    def share(kind: str) -> dict[str, Any]:
        total = sum(map(len, found[kind].values()))
        held = sum(len(links & kept[kind][f]) for f, links in found[kind].items())
        return {"kept": held, "of": total, "share": round(held / total, 4) if total else None}

    return {"filings": len({r for links in found.values() for r in links}), "tokens": dict(tokens),
            "tokens_kept_share": round(1 - tokens["left unread"] / tokens["all"], 4) if tokens["all"] else None,
            "named_links": share("named"), "unnamed_links_with_a_figure": share("figure"),
            "most_missed": missed.most_common(15)}


def sample_reads(root: Path, anchors: Iterable[str], manifest: str) -> list[Read]:
    """Every routed passage of every 10-K of the anchors, with its cached answer; a passage awaiting one is left out."""
    from ..annotation.fetch_semis import _load_manifest
    cache, model = model_arm.cache_folder(root), model_arm.extracting_model(root)
    chosen = set(anchors)
    out: list[Read] = []
    for entry in sorted(_load_manifest(root, manifest)["slots"].values(), key=lambda e: (e["anchor"], e["acceptance_datetime"])):
        if entry.get("status") != "ok" or entry["anchor"] not in chosen:
            continue
        _, passages, _ = model_arm.filing_rows(root, entry)
        for passage in passages:
            row = passage.row(entry["company"])
            answer = model_arm.answer(cache, model, row)
            if answer is not None:
                out.append(Read((entry["anchor"], entry["acceptance_datetime"][:10]), row["text"],
                                llm_arm.estimate_tokens(llm_arm.prompt_text(row)),
                                tuple((c.counterparty, c.role, c.exposure or "") for c in answer[0])))
    return out


def draw(anchors: Iterable[str], count: int, seed: int, exclude: Iterable[str] = ()) -> list[str]:
    pool = sorted(set(anchors) - set(exclude))
    return random.Random(seed).sample(pool, min(count, len(pool)))


def fit(root: Path, db: Path, manifest: str, anchors: Iterable[str], coverage: float = COVERAGE) -> tuple[PassageFilter, list[Read]]:
    """The filter fitted on the anchors' 10-Ks, read in full, with those reads."""
    from ..annotation.resolve_semis import NAMES
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as connection:
        names = KnownNames(sec_names(NAMES / "company_tickers.json"), graph_names(connection))
    reads = sample_reads(root, anchors, manifest)
    similarity = Similarity.fit([r.text for r in reads], [any(unnamed_with_figure(l) for l in r.links) for r in reads])
    return PassageFilter(names, similarity, choose_cutoff(reads, names, similarity, coverage)), reads


def fit_anchors(root: Path, manifest: str, companies: int = 8, seed: int = 20261215) -> list[str]:
    from ..annotation.fetch_semis import _load_manifest
    return draw({e["anchor"] for e in _load_manifest(root, manifest)["slots"].values() if e.get("status") == "ok"}, companies, seed)


def main(argv: list[str] | None = None) -> int:
    from ..annotation.fetch_semis import ALL_MANIFEST_NAME, _load_manifest
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True, help="the built graph whose names are known, opened read-only")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent / "annotation")
    parser.add_argument("--manifest", default=ALL_MANIFEST_NAME)
    parser.add_argument("--companies", type=int, default=8, help="companies in each sample (default: %(default)s)")
    parser.add_argument("--fit-seed", type=int, default=20261215)
    parser.add_argument("--test-seed", type=int, default=20261216)
    parser.add_argument("--coverage", type=float, default=COVERAGE)
    parser.add_argument("--out", type=Path, help="write the report as JSON here")
    args = parser.parse_args(argv)
    anchors = {e["anchor"] for e in _load_manifest(args.root, args.manifest)["slots"].values() if e.get("status") == "ok"}
    fitted_on = fit_anchors(args.root, args.manifest, args.companies, args.fit_seed)
    test_anchors = draw(anchors, args.companies, args.test_seed, exclude=fitted_on)
    keep, fit_reads = fit(args.root, args.db, args.manifest, fitted_on, args.coverage)
    report = {"fit": {"companies": fitted_on, "cutoff": round(keep.cutoff, 6), "coverage": args.coverage, **measure(fit_reads, keep)},
              "test": {"companies": test_anchors, **measure(sample_reads(args.root, test_anchors, args.manifest), keep)}}
    text = json.dumps(report, indent=1)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
