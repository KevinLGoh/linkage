"""A corpus for another industry: its own anchor file, fetched into its own manifest, links file and graph.

The semiconductor files (semis_manifest.json, semis_all_manifest.json, semis_all_links.json, graph/semis_all.sqlite) are
frozen records that the labelled sheets and the recall freeze depend on, so another industry never writes to them. A
corpus named `retail` keeps corpus_retail_survey.json, corpus_retail_manifest.json and corpus_retail_links.json under
the annotation folder, and graph/corpus_retail.sqlite. Its filings share annotation/filings/semis/, which is safe because
an anchor key is refused when another manifest holds it under another CIK.

Readers that look up registrants (store/master.py, store/load.py, resolve_semis, successions, check_relations) take every
corpus manifest found here as well as the semiconductor ones, so a firm fetched for one corpus is known to all of them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

PREFIX = "corpus_"
NAME = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")
MANIFEST_SUFFIX = "_manifest.json"


@dataclass(frozen=True)
class Corpus:
    name: str

    @property
    def stem(self) -> str:
        return f"{PREFIX}{self.name}"

    @property
    def manifest(self) -> str:
        return f"{self.stem}{MANIFEST_SUFFIX}"

    @property
    def links(self) -> str:
        return f"{self.stem}_links.json"

    @property
    def survey(self) -> str:
        return f"{self.stem}_survey.json"

    @property
    def db(self) -> Path:
        """Relative to the annotation folder."""
        return Path("graph") / f"{self.stem}.sqlite"

    def gexf(self, cutoff: str) -> Path:
        return Path("graph") / f"{self.stem}_{cutoff}_semantic.gexf"


def corpus(name: str) -> Corpus:
    """Raises:
        ValueError: the name is not lowercase letters and digits joined by underscores, or it names the semiconductor
            corpus, whose files are not corpus_* files.
    """
    if not NAME.fullmatch(name):
        raise ValueError(f"corpus name {name!r} must be lowercase letters and digits joined by underscores")
    if name == "semis":
        raise ValueError("the semiconductor corpus is the default; leave out the corpus name to use it")
    return Corpus(name)


def manifest_names(root: Path) -> tuple[str, ...]:
    """The manifest of every corpus fetched under `root`, by name."""
    return tuple(sorted(path.name for path in Path(root).glob(f"{PREFIX}*{MANIFEST_SUFFIX}")
                        if NAME.fullmatch(path.name[len(PREFIX):-len(MANIFEST_SUFFIX)])))


def saved_manifests(root: Path) -> tuple[Path, ...]:
    """Every fetch manifest saved under `root`, by name: the semiconductor ones, every corpus, and each other form or wave.
    For looking up filings a graph already names. Building from them all would take in trial fetches too."""
    return tuple(sorted(Path(root).glob(f"*{MANIFEST_SUFFIX}")))


def survey_names(root: Path) -> tuple[str, ...]:
    return tuple(name[:-len(MANIFEST_SUFFIX)] + "_survey.json" for name in manifest_names(root)
                 if (Path(root) / (name[:-len(MANIFEST_SUFFIX)] + "_survey.json")).is_file())
