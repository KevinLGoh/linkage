# U6 advanced retrieval benchmark

Date: 2026-11-04. Written before any model ran on any filing. Results are added below once measured, and nothing above the results heading changes after that.

## The question

Does a learned method beat `bm25_v1` by enough to justify its cost? If not, the complexity is dropped. **U6 changes no product code.** The product stays standard library only, and models stay in tooling. A method that wins earns a separate decision about how, or whether, it enters the product.

## Methods

| Method | How it works |
|---|---|
| BM25 | `bm25_v1`, unchanged |
| Dense | Cosine similarity over one embedding per passage, exhaustive within the filing |
| BM25 + dense | Reciprocal rank fusion of the top 100 of each, k = 60 |
| BM25 + ColBERT | Chosen on dev: fusion with exhaustive ColBERT, or ColBERT reranking BM25's top 100 |
| BM25 + ColBERT + reranker | A cross-encoder reranks the top 50 of BM25 + ColBERT |

All methods search one filing's passages, leave out headings and table placeholders as BM25 does, and break equal scores towards the earlier passage. Long passages are cut at each model's token limit, with no chunking, so every result is still one exact passage.

## Choosing on dev

Dev has 30 queries, so differences are noisy. Only these options are tried, and each slot takes the best nDCG@10, with ties going to the first listed. The dense slot is judged on Dense alone, the ColBERT slot on BM25 + ColBERT, and the reranker slot on the full stack, in that order:

| Slot | Options |
|---|---|
| Dense model | `BAAI/bge-base-en-v1.5`, `sentence-transformers/all-mpnet-base-v2` |
| ColBERT model | `answerdotai/answerai-colbert-small-v1`, `colbert-ir/colbertv2.0` |
| Reranker model | `cross-encoder/ms-marco-MiniLM-L-6-v2`, `BAAI/bge-reranker-base` |
| Text given to models | Passage alone, or headings followed by the passage |

These are established models chosen for running on a CPU, not a survey of the newest. A better model could score higher, so a loss here means these models lost, not that learned retrieval cannot win.

## Holdout and labels

The same 12 filings and 60 queries as U5, so the baseline carries over. **Those labels are already seen.** I read the queries and BM25's misses while auditing U5. Nothing about the models or their settings is chosen on them, and everything is frozen on dev before any model runs on them.

U5's labels were written without any ranking, so they leave out relevant passages that a new method may find. Scoring on them alone would penalise exactly the methods under test. So:

1. Every method's top 10 for each holdout query is pooled, without showing any score.
2. Separate agents judge each pooled passage 0, 1 or 2, seeing only the query and the passage. They are not told which method found it, or whether it already has a label.
3. An existing label stands. A judge's grade fills in only unlabelled passages. Where the two overlap, agreement is reported, which gives the labels the second reader they lacked.
4. The combined labels are locked by hash, and all methods are scored once, BM25 included.

Passages outside every pool count as not relevant. Figures on U5's original labels are reported alongside.

## How a winner is decided

Measured on the holdout, with paired differences from BM25 and 95% bootstrap intervals that resample whole filings, because queries from one filing are not independent.

A method **beats BM25** only if all of these hold:

| Test | Mark |
|---|---|
| Gain in overall nDCG@10 | At least 0.05, with the interval above 0 |
| Gain in Recall@10 | Interval not wholly below 0 |
| Loss on keyword and question queries, each by nDCG@10 | No more than 0.03 |

Among methods that beat BM25, the **simplest wins** unless a more complex one gains at least 0.03 more nDCG@10, with its paired interval above 0. Complexity runs in the order of the methods table. If none beats BM25, BM25 stays and the complexity is dropped.

With 12 filings, intervals will be wide. An inconclusive result counts as not beating BM25.

## Costs recorded for each method

Indexing time per filing, query time, memory for one filing's index, weights size and dependencies, all on this CPU. These inform the later product decision but do not decide the winner.

## Results

**Dense wins under the rule set in advance.** `BAAI/bge-base-en-v1.5` lifts nDCG@10 from 0.518 to 0.699 and Recall@10 from 0.647 to 0.838. Nearly all of that gain comes from queries that do not use the filing's words. On queries that do, dense and BM25 are close. No product code changed.

### Holdout, on pooled labels

60 queries on 12 filings, scored once, with labels locked at `125298bc…`.

| Method | Recall@5 | Recall@10 | Hit@10 | MRR | nDCG@10 |
|---|---:|---:|---:|---:|---:|
| BM25 | 0.549 | 0.647 | 0.717 | 0.523 | 0.518 |
| **Dense** | **0.751** | **0.838** | **0.933** | **0.773** | **0.699** |
| BM25 + dense | 0.714 | 0.787 | 0.900 | 0.673 | 0.634 |
| BM25 + ColBERT | 0.731 | 0.768 | 0.883 | 0.739 | 0.651 |
| BM25 + ColBERT + reranker | 0.701 | 0.772 | 0.883 | 0.709 | 0.637 |

### The decision

| Method | nDCG@10 gain over BM25 | 95% interval | Beats BM25 |
|---|---:|---|---|
| Dense | 0.181 | 0.125 to 0.244 | Yes |
| BM25 + ColBERT | 0.133 | 0.073 to 0.199 | Yes |
| BM25 + ColBERT + reranker | 0.120 | 0.064 to 0.183 | Yes |
| BM25 + dense | 0.116 | 0.076 to 0.153 | Yes |

All four pass, and none lost nDCG@10 on keyword or question queries. So the simplest wins unless something more complex adds at least 0.03. None does: each scores lower than dense, by 0.048 to 0.065. Adding BM25 to dense through fusion made it worse overall, and the reranker added nothing to ColBERT, so **hybrids, ColBERT and the reranker are all dropped.**

### Where the gain comes from

| Queries | Count | BM25 nDCG@10 | Dense nDCG@10 | Gain interval |
|---|---:|---:|---:|---|
| Keyword and question | 36 | 0.750 | 0.794 | -0.013 to 0.103 |
| Paraphrase | 24 | 0.170 | 0.556 | 0.260 to 0.512 |

- **The overall gain depends on how often agents ask this way.** Paraphrases are 40% of these queries by my design, not by measurement. Without them, dense is not shown to be better, though it did not do worse.
- **Dense did well on every filing,** with a gain on all 12, from 0.022 on the TSMC 20-F to 0.433 on Alphabet. It beat BM25 by more than 0.05 on 33 queries and lost by as much on 16.
- **Where BM25 did better:** of its 8 largest wins, 6 are keyword or question queries, several using a filing's exact terms such as named rules or programmes. Dense still found an answer in the top 10 on those 8. I did not read the other 8 losses.
- **Dense still misses.** 4 paraphrases, out of 60 queries, have no answer in its top 10.

### Checks on the result

| Check | Result |
|---|---|
| U5's original labels instead of pooled ones | Same order at the top: dense 0.650, BM25 0.490 |
| Judges' grades replacing labels where both exist, on the 58 queries that keep an answer | Dense 0.699, BM25 0.506, gain interval 0.137 to 0.254 |
| Dev, on 30 queries and incomplete labels | Dense 0.764, BM25 0.565, a similar gain |
| Dense rankings recomputed on one filing | Identical. On one thread, vectors differ by up to 3e-7, and rankings are unchanged |

**Second reader:** on the 210 passages both graded, labeller and judge gave the same grade 71.9% of the time, and agreed on whether a passage was relevant 82.4% of the time. No passage labelled 2 was judged 0. All 37 that a judge rejected had been labelled 1.

### Costs on this CPU

| Method | Query time, median | Index for JPMorgan's 3,305 passages | Index time |
|---|---:|---:|---|
| BM25 | 11 ms, including the build | None stored | None |
| Dense | 54 ms | 10 MB | 20 to 30 ms per passage, including parsing the filing: 68 s for JPMorgan |
| BM25 + ColBERT | 71 ms | 41 MB on disk, about twice that in memory | 63 s for JPMorgan |
| With reranker | About 1,100 ms: 1,034 ms for the reranker alone | As above | As above |

- **Dense needs about 1.4 GB:** 437 MB of weights plus a 962 MB tooling environment, which also holds packages dense does not need. BM25 needs nothing beyond the standard library.
- **Dense must store its index.** Indexing takes about 30 s for a typical filing, so unlike BM25 it cannot rebuild for each call.
- Two filings took far longer to index with dense, 625 s and 1,141 s of wall time, against 13 to 68 s for the rest, and ColBERT was slow on the same two. I think other work or sleep on this machine caused that, but did not confirm it, and I left them out of the per-passage figure.
- Time to load the model was not measured.

### What limits these figures

- **All judgement came from AI agents, with no human reader.** Labellers and judges were separate, but they are the same kind of model and may share blind spots, so the second reader is not independent in the way a person would be.
- **The holdout had been seen.** I read its queries and BM25's misses while auditing U5. All choices were frozen on dev first, but it is not a fresh holdout.
- **Judges differed in strictness.** Four judges each took a batch and no passage was graded twice, and one graded multi-part queries strictly. Comparisons within a query are unaffected, since every method's passages for a query had one judge.
- **Pool depth was 10.** A passage outside every method's top 10 counts as not relevant, which mainly affects MRR beyond rank 10.
- **Hybrid settings were limited.** Dev chose ColBERT as a reranker of BM25's top 100, so it cannot reach a passage BM25 misses. Fusion used fixed k = 60 and equal weights. A better hybrid may exist, and dev had too few queries to search for one.
- **Labels on dev were incomplete,** which may have affected the choice of models and settings.
- **Two model settings come from memory, not the model files.** `colbertv2.0` and `answerai-colbert-small` publish their settings in a file I did not download. I used ColBERT's defaults, with 180 document tokens and no attention to query padding. This affects ColBERT only, not dense.
- **Long passages are cut** at each model's limit, 512 tokens for the winner.
- **Tables are still not covered,** by any method or query.

### A bug caught before any run

A check on one small filing, before the dev grid, showed that my ColBERT code never sent its marker token. The tokenizer splits `[unused0]` into ordinary word pieces. I fixed it and rebuilt those indexes, and no reported figure used the broken version.
