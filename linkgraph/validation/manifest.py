"""The freeze manifest: everything a Phase 3 result depends on, pinned, and a verifier that refuses to go on when any of it
has changed (PLAN.md, Evidence-grounded LLM extraction: paper trading starts only once the whole extraction and
prediction pipeline is frozen).

A manifest pins:
- the SHA-256 of every source file the pipeline runs: the import closure, found by reading each file's imports with
  `ast`, of PIPELINE_ENTRIES, with the `__init__.py` of every package on the way. So nothing pinned imports anything
  unpinned. The pipeline runs annotation modules too (corpus extraction, resolution, and the helpers `store/load.py` and
  the extraction arms import), so they are pinned. Left out is every file the closure does not reach: the tests
  (outside the package), the annotation scripts nothing imports (sheet checks, arm comparison, runbook), the parsing
  benchmarks, the question layer, search, the structured branch, the Gephi export, the entity, temporal and
  graph checks nothing calls yet, and every data file. The pipeline's
  data inputs (filings, link files) are pinned only through the graph database they built;
- the ruleset, mapper, method, prompt and identity scheme names the package declares, read from every file, run or
  not (so a change to the BM25 METHOD fails verification though search is not run), and the code tags of
  `extract/arm_tags.py`;
- the pins of `requirements-*.txt` and the versions installed. A pinned distribution installed at another version
  refuses creation and fails verification; one not installed is recorded as such, since the pipeline cannot be using it;
- what the code declares about the extraction model and prompt, and a plain statement of what it does not;
- the graph each store of the study holds, and the database file behind it;
- what each graph stores about the extraction that built it (`graph_extraction`): extractor, rules hash, code tag, link
  file hash, and the models and prompt versions of LLM links, or a plain statement that the graph stores none;
- the variant log as a prefix: its bytes when the manifest is made. After it the log may hold only this manifest's
  Phase 3 run, written by `final.final_test` as its result line and a marker line; any other line fails verification;
- the selection criteria file and digest, the selection, and `spec.FROZEN`.

A manifest is refused while `spec.FROZEN` is False unless the study is synthetic, and then it says so. Creating one
writes a new file and never overwrites one."""

from __future__ import annotations

import ast
import json
import re
import sqlite3
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..core.errors import LinkgraphError
from ..research import spec
from ..research.relations import Study
from ..store.temporal import Store, extraction_identity
from .records import digest_of, file_sha256, sha256, stamp, utc_now, write_new
from .selection import MARKER, Selection, load_criteria, log_lines, reads

PACKAGE = Path(__file__).resolve().parent.parent
PIPELINE_ENTRIES = (
    "annotation/fetch_semis.py",        # fetches the corpus filings
    "annotation/corpus_links.py",       # extracts and source-checks the links
    "annotation/resolve_semis.py",      # resolves counterparties to registrants
    "store/load.py",                    # loads the links into the point-in-time store
    "extract/llm_arm.py", "extract/hybrid.py", "extract/verify.py",
    "research/*.py",
    "validation/*.py",
)
DECLARED = ("RULESET", "INDEX", "PARSER", "MAPPER", "VALIDATOR", "RECOVERY", "METHOD", "SCHEMES", "FACT_SCHEME", "PROMPT_VERSION",
            "PINNED_VERSION", "MODEL")
EXTRACTION_FILES = ("extract/llm_arm.py", "extract/hybrid.py", "extract/verify.py")
EXTRACTION_NAMES = ("PROMPT_VERSION", "SYSTEM", "TOOL", "MAX_OUTPUT")
NOT_RECORDED = (
    "No file declares the extraction model. It is the --model argument of extract/llm_arm.py, hybrid.py and verify.py, "
    "and is written only into run file names under annotation/labels/runs and the 'model' field of cached answers.",
    "No sampling setting (temperature, top_p, seed) is set anywhere; requests take the provider's defaults.",
    "A provider can change the weights behind a model id; nothing here can pin them.",
    "The graph database records each assertion's method (text, table, xbrl, ex21, llm). What extracted its links is pinned "
    "under graph_extraction only as far as the graph stores it, and a graph built before that was stored holds none.",
)
NO_IDENTITY = ("This graph stores no extraction identity: nothing in it says which extractor, rules, code, model or prompt "
               "produced its links.")
AT_LOAD = ("Some of this graph's extraction identity was recorded when the graph was loaded, not when its links were "
           "extracted: it names the rules present at load, which need not be the rules that ran.")
SYNTHETIC_STATEMENT = "Synthetic study, made up to test the code: this manifest freezes no research result."
_PIN = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*==\s*([^\s#;]+)")


def _module(root: Path, parts: Sequence[str]) -> Path | None:
    base = root.joinpath(*parts)
    if (base / "__init__.py").is_file():
        return base / "__init__.py"
    if parts and base.with_suffix(".py").is_file():
        return base.with_suffix(".py")
    return None


def _imported(root: Path, file: Path) -> tuple[set[Path], set[str]]:
    """The package files one file imports, and the imports of the package it could not resolve."""
    relative = file.relative_to(root)
    package = relative.parent.parts
    found, unresolved = set(), set()

    def add(parts: Sequence[str], names: Iterable[str] = ()) -> None:
        module = _module(root, parts)
        if module is None:
            unresolved.add(".".join((root.name, *parts)))
            return
        found.add(module)
        for name in names:
            child = _module(root, (*parts, name))
            if child is not None:
                found.add(child)

    for node in ast.walk(ast.parse(file.read_bytes(), filename=str(file))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                head, *rest = alias.name.split(".")
                if head == root.name:
                    add(rest)
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level == 0:
                head, *rest = (node.module or "").split(".")
                if head == root.name:
                    add(rest, names)
            elif node.level - 1 <= len(package):
                base = package[:len(package) - (node.level - 1)]
                add((*base, *(node.module.split(".") if node.module else ())), names)
    return found, unresolved


def pipeline_sources(root: Path = PACKAGE, entries: Sequence[str] = PIPELINE_ENTRIES) -> tuple[dict[str, str], list[str]]:
    """The SHA-256 of each file in the import closure of the entries, by path under `root`, and any import of the
    package that names no file.

    Raises:
        LinkgraphError: an entry names no file.
    """
    root = root.resolve()
    queue = []
    for entry in entries:
        matched = sorted(root.glob(entry))
        if not matched:
            raise LinkgraphError(f"manifest: the pipeline entry {entry} names no file under {root}")
        queue.extend(path.resolve() for path in matched)
    seen: set[Path] = set()
    unresolved: set[str] = set()
    while queue:
        file = queue.pop()
        if file in seen:
            continue
        seen.add(file)
        for depth in range(len(file.relative_to(root).parts)):
            init = root.joinpath(*file.relative_to(root).parts[:depth], "__init__.py")
            if init.is_file() and init not in seen:
                queue.append(init)
        found, missing = _imported(root, file)
        unresolved |= missing
        queue.extend(found - seen)
    return {path.relative_to(root).as_posix(): file_sha256(path) for path in sorted(seen)}, sorted(unresolved)


def left_out(root: Path, pinned: Iterable[str]) -> dict[str, Any]:
    """The Python files under `root` the closure does not reach, and how many other files there are."""
    root, pinned = root.resolve(), set(pinned)
    files = [p for p in root.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
    python = sorted(p.relative_to(root).as_posix() for p in files if p.suffix == ".py")
    return {"python": [name for name in python if name not in pinned],
            "other_files": sum(1 for p in files if p.suffix != ".py")}


def _literal(node: ast.AST) -> Any:
    try:
        value = ast.literal_eval(node)
    except ValueError:
        return {"not_a_literal": "pinned through the file's digest"}
    if isinstance(value, str) and len(value) > 120:
        return {"sha256": sha256(value.encode("utf-8")), "characters": len(value)}
    return json.loads(json.dumps(value, default=list))


def _assignments(file: Path, names: Sequence[str]) -> dict[str, Any]:
    found = {}
    for node in ast.parse(file.read_bytes(), filename=str(file)).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name) and target.id in names:
                found[target.id] = _literal(value)
    return found


def declared_names(root: Path = PACKAGE) -> dict[str, dict[str, Any]]:
    """The DECLARED names each Python file under `root` assigns at module level, by path."""
    root = root.resolve()
    found = {}
    for file in sorted(root.rglob("*.py")):
        if "__pycache__" not in file.parts:
            names = _assignments(file, DECLARED)
            if names:
                found[file.relative_to(root).as_posix()] = names
    return found


def arm_code_tags(root: Path = PACKAGE) -> dict[str, Any]:
    """`arm_tags.tag` for each arm under `root`, or the files it lacks there."""
    from ..extract import arm_tags
    tags = {}
    for arm, sources in arm_tags.SOURCES.items():
        missing = [name for name in sources if not (root / name).is_file()]
        tags[arm] = {"missing": missing} if missing else arm_tags.tag(arm, root)
    return tags


def extraction_declarations(root: Path = PACKAGE) -> dict[str, Any]:
    """What the extraction code declares about its prompt and settings, and what nothing records."""
    files = {name: _assignments(root / name, EXTRACTION_NAMES) if (root / name).is_file() else {"missing": True}
             for name in EXTRACTION_FILES}
    return {"files": files, "model": None, "not_recorded": list(NOT_RECORDED)}


def installed_version(distribution: str) -> str | None:
    try:
        return metadata.version(distribution)
    except metadata.PackageNotFoundError:
        return None


def requirements(root: Path = PACKAGE) -> dict[str, Any]:
    """The pins of every `requirements-*.txt` under `root`, the installed versions, and where they differ."""
    pins: dict[str, dict[str, str]] = {}
    for file in sorted(root.glob("requirements-*.txt")):
        pins[file.name] = {m.group(1).lower(): m.group(2) for line in file.read_text(encoding="utf-8").splitlines()
                           if (m := _PIN.match(line))}
    wanted: dict[str, set[str]] = {}
    for found in pins.values():
        for name, version in found.items():
            wanted.setdefault(name, set()).add(version)
    installed = {name: installed_version(name) for name in sorted(wanted)}
    mismatches = sorted(f"{name}: pinned {' and '.join(sorted(versions))}, installed {installed[name]}"
                        for name, versions in wanted.items()
                        if installed[name] is not None and (len(versions) > 1 or installed[name] not in versions))
    return {"pins": pins, "installed": installed, "mismatches": mismatches}


def _store_file(store: Store) -> str | None:
    for row in store.db.execute("PRAGMA database_list"):
        if row[1] == "main":
            return row[2] or None
    return None


def graph_digests(study: Study) -> dict[str, Any]:
    """For each store of the study, the SHA-256 of its SQL dump as its connection reads it, and of the database file
    behind it, if any.

    Raises:
        LinkgraphError: a file-backed store holds uncommitted changes, so its file is not what the study reads.
    """
    found = {}
    for name in ("conventional", "extracted"):
        store = getattr(study, name)
        if store is None:
            found[name] = None
            continue
        file = _store_file(store)
        if file is not None and store.db.in_transaction:
            raise LinkgraphError(f"manifest: the {name} store has uncommitted changes; commit them before freezing")
        content = sha256("\n".join(store.db.iterdump()).encode("utf-8"))
        found[name] = {"content_sha256": content, "file": file, "file_sha256": file_sha256(file) if file else None}
    return found


def identity_of(db: sqlite3.Connection) -> dict[str, Any]:
    """The graph's stored extraction identity, with plain statements of what it lacks."""
    found = extraction_identity(db)
    if found is None:
        return {"stored": False, "statements": [NO_IDENTITY]}
    statements = []
    if not found["identities"]:
        statements.append(NO_IDENTITY)
    if any(identity["recorded"] == "load" for identity in found["identities"]):
        statements.append(AT_LOAD)
    if found["documents_without_identity"]:
        statements.append(f"{found['documents_without_identity']} document(s) have no extraction identity.")
    if found["llm_assertions_without_model"]:
        statements.append(f"{found['llm_assertions_without_model']} LLM assertion(s) carry no model or prompt version.")
    return {"stored": True, **found, "statements": statements}


def graph_extraction(study: Study) -> dict[str, Any]:
    """For each store of the study, what it stores about the extraction that built its links."""
    return {name: None if getattr(study, name) is None else identity_of(getattr(study, name).db)
            for name in ("conventional", "extracted")}


def _file_extraction(file: str) -> dict[str, Any]:
    db = sqlite3.connect(f"{Path(file).resolve().as_uri()}?mode=ro", uri=True)
    try:
        return identity_of(db)
    finally:
        db.close()


def log_prefix(log: str | Path) -> dict[str, Any]:
    data = Path(log).read_bytes() if Path(log).exists() else b""
    if data and not data.endswith(b"\n"):
        raise LinkgraphError(f"manifest: the log {log} ends inside a line")
    return {"path": str(Path(log).resolve()), "bytes": len(data), "lines": data.count(b"\n"), "sha256": sha256(data)}


@dataclass(frozen=True)
class Manifest:
    record: dict
    digest: str
    path: str

    @property
    def synthetic(self) -> bool:
        return self.record["synthetic"]

    @property
    def variant(self) -> dict:
        return self.record["selection"]["variant"]

    @property
    def log(self) -> str:
        return self.record["log"]["path"]


def _parts(*, root: Path, entries: Sequence[str]) -> dict[str, Any]:
    sources, unresolved = pipeline_sources(root, entries)
    return {"root": str(root.resolve()), "entries": list(entries), "sources": sources,
            "unresolved_imports": unresolved, "left_out": left_out(root, sources),
            "declared": declared_names(root), "arm_tags": arm_code_tags(root),
            "extraction": extraction_declarations(root), "requirements": requirements(root)}


def create_manifest(path: str | Path, study: Study, selection: Selection, *, criteria: str | Path,
                    root: Path = PACKAGE, entries: Sequence[str] = PIPELINE_ENTRIES) -> Manifest:
    """Pin the pipeline, the graph, the log, the criteria and the selection in a new file.

    Raises:
        LinkgraphError: `spec.FROZEN` is False and the study is not synthetic; the selection was not made from this log,
            these criteria or this study's panel; the log already reads the Phase 3 period; a pinned distribution is
            installed at another version; a real study's store is not a committed database file; or the file exists.
    """
    synthetic = study.panel.synthetic
    if not synthetic and not spec.FROZEN:
        raise LinkgraphError("manifest: RESEARCH.md is not frozen, so only a synthetic study may be frozen")
    if selection.synthetic != synthetic or selection.panel_source != study.panel.source:
        raise LinkgraphError("manifest: the selection was made on another panel than the study's")
    saved = load_criteria(criteria)
    if saved.digest != selection.criteria_digest:
        raise LinkgraphError(f"manifest: the selection used criteria {selection.criteria_digest}, not {saved.digest}")
    log = Path(selection.log)
    lines = log_lines(log)
    if selection.line_sha256 not in {line.sha256 for line in lines}:
        raise LinkgraphError(f"manifest: the selected line is not in the log {log}")
    if any(MARKER in line.record or reads(line, spec.PHASE_3_TEST) for line in lines):
        raise LinkgraphError("manifest: the log already reads the Phase 3 test period")
    parts = _parts(root=root, entries=entries)
    if parts["requirements"]["mismatches"]:
        raise LinkgraphError(f"manifest: installed versions differ from their pins: {parts['requirements']['mismatches']}")
    graphs = graph_digests(study)
    if not synthetic and any(found is not None and found["file"] is None for found in graphs.values()):
        raise LinkgraphError("manifest: a real study's graph must be a database file the verifier can read again")
    record = {"kind": "linkgraph freeze manifest", "created_at": stamp(utc_now()), "synthetic": synthetic,
              "statements": [SYNTHETIC_STATEMENT] if synthetic else [], "spec_frozen": spec.FROZEN,
              "panel_source": study.panel.source, **parts, "graphs": graphs,
              "graph_extraction": graph_extraction(study), "log": log_prefix(log),
              "criteria": {"path": saved.path, "digest": saved.digest, "file_sha256": saved.file_sha256,
                           "saved_at": saved.saved_at},
              "selection": selection.record()}
    digest = digest_of(record)
    write_new(path, json.dumps({**record, "digest": digest}, indent=1, sort_keys=True) + "\n")
    return Manifest(record, digest, str(Path(path).resolve()))


def read_manifest(path: str | Path) -> Manifest:
    """The manifest as written.

    Raises:
        LinkgraphError: the file does not match its own digest.
    """
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    digest = record.pop("digest", None)
    if digest != digest_of(record):
        raise LinkgraphError(f"manifest: {path} does not match its digest; it was edited")
    return Manifest(record, digest, str(Path(path).resolve()))


def phase_3_marker(manifest: Manifest, result: dict, result_sha256: str, spreads_sha256: str | None) -> dict:
    """The line `final.final_test` adds after its result line. It copies the result's `run`, so the log's variant count,
    and so Holm's adjustment, is unchanged by it."""
    return {"recorded_at": stamp(utc_now(), "seconds"), "run": result["run"],
            MARKER: {"manifest_digest": manifest.digest, "result_sha256": result_sha256,
                     "spreads_sha256": spreads_sha256}}


def phase_3_result(manifest: Manifest) -> tuple[dict | None, list[str]]:
    """This manifest's Phase 3 result line, if the log holds it after the pinned prefix, and every problem with what
    follows the prefix."""
    pinned = manifest.record["log"]
    path = Path(pinned["path"])
    data = path.read_bytes() if path.exists() else b""
    if len(data) < pinned["bytes"] or sha256(data[:pinned["bytes"]]) != pinned["sha256"]:
        return None, [f"the variant log {path} was edited or cut before the end the manifest pinned"]
    tail = [json.loads(raw) for raw in data[pinned["bytes"]:].splitlines() if raw.strip()]
    raws = [raw for raw in data[pinned["bytes"]:].splitlines() if raw.strip()]
    if not tail:
        return None, []
    start, end = (day.isoformat() for day in spec.PHASE_3_TEST)
    if len(tail) == 2:
        result, marker = tail
        run = result.get("run", {})
        own = marker.get(MARKER) or {}
        if ("result" in result and MARKER not in result and run.get("variant") == manifest.variant
                and run.get("benchmark") is None and run.get("synthetic") == manifest.synthetic
                and (run["dates"].get("requested_start"), run["dates"].get("requested_end")) == (start, end)
                and own.get("manifest_digest") == manifest.digest and own.get("result_sha256") == sha256(raws[0])
                and marker.get("run") == run):
            return result, []
    return None, [f"the variant log has {len(tail)} line(s) after the manifest that are not this manifest's Phase 3 run"]


def manifest_problems(path: str | Path, *, study: Study | None = None) -> tuple[Manifest | None, list[str]]:
    """The manifest and every way the pipeline, graph, log, criteria or environment now differs from it. With a study,
    its stores and panel are checked against it too."""
    try:
        manifest = read_manifest(path)
    except (LinkgraphError, OSError, ValueError) as error:
        return None, [str(error)]
    record, problems = manifest.record, []
    if not manifest.synthetic and not spec.FROZEN:
        problems.append("the manifest is not synthetic and RESEARCH.md is not frozen")
    if record["spec_frozen"] != spec.FROZEN:
        problems.append(f"spec.FROZEN is {spec.FROZEN}, not {record['spec_frozen']} as when frozen")
    try:
        now = _parts(root=Path(record["root"]), entries=record["entries"])
    except (LinkgraphError, OSError, SyntaxError) as error:
        return manifest, problems + [f"the pipeline cannot be read again: {error}"]
    pinned, current = record["sources"], now["sources"]
    for name in sorted(set(pinned) | set(current)):
        if pinned.get(name) != current.get(name):
            state = "is new" if name not in pinned else "is gone" if name not in current else "changed"
            problems.append(f"source file {name} {state}")
    for key in ("declared", "arm_tags", "extraction", "unresolved_imports"):
        if record[key] != now[key]:
            problems.append(f"the {key.replace('_', ' ')} differ from the manifest's")
    pins, installed = record["requirements"], now["requirements"]
    if pins["pins"] != installed["pins"]:
        problems.append("the requirement pins changed")
    problems += [f"installed version differs from its pin: {item}" for item in installed["mismatches"]]
    for name, version in installed["installed"].items():
        if pins["installed"].get(name) != version:
            problems.append(f"{name} is installed at {version}, not {pins['installed'].get(name)} as when frozen")
    pinned_extraction = record.get("graph_extraction")
    if pinned_extraction is None:
        problems.append("the manifest pins no graph extraction identity; it was made before graphs stored one")
    for name, found in record["graphs"].items():
        if found and found["file"] and (not Path(found["file"]).is_file()
                                         or file_sha256(found["file"]) != found["file_sha256"]):
            problems.append(f"the {name} graph database {found['file']} changed")
        if found and found["file"] and pinned_extraction is not None and Path(found["file"]).is_file():
            try:
                if _file_extraction(found["file"]) != pinned_extraction.get(name):
                    problems.append(f"the {name} graph's stored extraction identity differs from the manifest's")
            except sqlite3.Error as error:
                problems.append(f"the {name} graph's extraction identity cannot be read: {error}")
    if study is not None:
        if study.panel.synthetic != manifest.synthetic:
            problems.append("the study's panel is synthetic and the manifest's is not, or the other way round")
        try:
            if graph_digests(study) != record["graphs"]:
                problems.append("the study's graph is not the one the manifest pinned")
        except LinkgraphError as error:
            problems.append(str(error))
        if pinned_extraction is not None and graph_extraction(study) != pinned_extraction:
            problems.append("the study's graph extraction identity is not the one the manifest pinned")
    problems += phase_3_result(manifest)[1]
    criteria = record["criteria"]
    try:
        saved = load_criteria(criteria["path"])
        if (saved.digest, saved.file_sha256) != (criteria["digest"], criteria["file_sha256"]):
            problems.append("the selection criteria file changed")
    except (LinkgraphError, OSError, ValueError, KeyError) as error:
        problems.append(f"the selection criteria cannot be read: {error}")
    return manifest, problems


def verify_manifest(path: str | Path, *, study: Study | None = None) -> Manifest:
    """The manifest, if nothing it pins has changed.

    Raises:
        LinkgraphError: anything differs; the message lists every difference.
    """
    manifest, problems = manifest_problems(path, study=study)
    if problems or manifest is None:
        raise LinkgraphError(f"manifest {path} does not verify: " + "; ".join(problems))
    return manifest
