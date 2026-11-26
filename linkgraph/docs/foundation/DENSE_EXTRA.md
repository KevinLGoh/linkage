# Optional dense search

Date: 2026-11-04. Decided by the project owner after [U6](U6_RETRIEVAL.md): dense search enters the product as an optional extra, and BM25 stays the default.

## How it works

```python
from linkgraph.search import dense

dense.search(passages, query, digest=...)
```

- **BM25 is unchanged and stays the default.** The core still needs only the standard library.
- **Dense is exactly what U6 measured:** `BAAI/bge-base-en-v1.5` at revision `a5beb1e3e68b`, on passage text, searching the same passages as BM25.
- **Results are still exact filing text.** The model only ranks passages, and each result is a passage from `documents/passages/` that can be opened by its `narrative_id`.
- **A missing install is refused, with the fix.** It never falls back to BM25 quietly, because a caller would then believe it had searched by meaning. Refusal comes before anything is fetched from SEC.

## Installing it

There is no package metadata in this project yet, so the extra is a requirements file, pinned to the versions U6 measured.

```bash
pip install -r linkgraph/requirements-dense.txt
```

```bash
python -c 'from linkgraph.search import dense; dense.install_model()'
```

The second command is the only thing that downloads a model. It is not a tool, so an agent cannot call it. It fetches six named files of the pinned revision. Searching only ever reads local files, and runs no code from the model's repository.

## The rule that changed

The product was standard library only, enforced by the architecture and characterisation tests. Both now allow one exception: `search/dense.py` may use `numpy`, `torch`, `transformers` and `huggingface_hub`, only inside functions. The test fails on any other package, on those packages in any other module, and on importing them when the module loads. Another test confirms that importing the product loads none of them.

## Stored vectors

Unlike BM25, dense must store its index, since building one takes about 30 s for a typical filing. Vectors go under `LINKGRAPH_CACHE`, in `dense/<revision>/<narrative digest>.npy`.

- **They cannot go stale.** A changed filing or ruleset has a new digest, and a new model revision has a new folder.
- **Pickles are never loaded,** and vectors of the wrong shape, or that are not finite and unit length, are rebuilt.
- **A store that cannot be written still gives results,** and `index` reports `built_not_saved`.
- **Vectors not used for `LINKGRAPH_CACHE_KEEP`, 30 days by default, are removed** (since 2026-11-24). A search that reads them marks them used, and pruning runs after a write, at most once a day for all processes sharing the store. A removed filing's vectors are built again at its next dense search, which can take a minute. They take about 3 KB per passage: 10 MB for JPMorgan's filing. The real search path with pruning has not been run here, since this environment has no numpy.

## Checks

| Check | Result |
|---|---|
| Product code against U6's recorded rankings, on all 60 holdout queries, with indexes rebuilt | Identical, top 50 of each |
| Search with stored vectors, median | 58 ms |
| Model loads from only the six files the install command fetches | Yes |
| Missing packages or a missing model | Refused with the fix, before any SEC fetch |

## What this does not promise

- **Dense results are not reproducible in the way BM25's are.** U5 proved BM25 identical across Python 3.10 to 3.14. Dense rests on floating-point work in third-party packages. Results include the model and revision, and were identical across thread counts on one filing, but they have not been compared across platforms or package versions.
- **Dense has only run on this machine's CPU, on Python 3.12,** and a clean install has not been tested. The install command ran, but found its files already cached, so it downloaded nothing.
- **The live check is one filing and one query.** On 2026-11-04, a dense search for Sherwin-Williams through the real filing lookup gave the pinned digest `18129ba7…`, built its index, and returned environmental remediation passages from both documents. The document hashes equal those of the earlier live runs, so the filing's bytes probably came from the 24-hour cache.
- **Everything in [U6's limits](U6_RETRIEVAL.md) applies,** especially that most of the gain comes from queries that do not use the filing's words.
- **Tables are still not searched,** by either method.
