# U7 agent integration

Date: 2026-11-04. Written before the integration was built or any question was written. Results are added below once measured, and nothing above the results heading changes after that.

## The goal

An agent should be able to answer questions that need both numbers and prose, such as "why did free cash flow fall?", with every claim tracing back to SEC bytes. The agent does the reasoning. The product supplies evidence and checks citations, and never writes an answer.

## The gaps

| Gap | Effect | Fix |
|---|---|---|
| Facts reach an agent only through files on disk | An agent with only tools cannot read a number | An evidence tool returns facts and passages together |
| Nothing checks a citation | A wrong quote or number looks exactly like a right one | `filing.verify_citations` checks each against the filing |
| A fact's `evidence_id` hashes the raw response | SEC's per-response script changes it on every fetch, so a saved citation breaks | A new `fact_id`, built on `content_sha256` |

`evidence_id` stays as it is, because accepted `xbrl/` output depends on it. Only the new layer uses `fact_id`.

## What is built

- **`checks/`** is deterministic and uses only the standard library. It selects facts, gives them stable identifiers and checks citations. It has no model, and it fetches nothing.
- **The evidence tool** takes one filing, a question and optional concept names. It returns the matching facts, the best passages with the passages around them, and both sources. A concept name that matches nothing is reported with similar names from that filing, never silently dropped. If facts cannot be read, passages still return and it says so.
- **`filing.verify_citations`** checks each citation. A passage citation passes only if its quote is in that exact passage, ignoring differences in whitespace. A fact citation passes only if its value equals the fact's normalised value.

A pass says the text or number is in the filing. It does not say the agent's reasoning is right, and the result states this.

## What is not built

No answer writing, no question routing, and no boosting of likely sections. The plan raised routing as a possibility, but U6 measured no need for it, and it can be added if this evaluation shows one.

## How it is evaluated

Real agents answer real questions using only these tools, offline from corpus bytes, as a command line.

- **6 filings, 2 questions each, 12 in all:** Apple, Chevron, Home Depot, Bank of America, Johnson & Johnson (10-Q) and Art's-Way (small). None of them were used to label or tune search.
- **Questions and gold labels come from a separate agent,** before any answer exists: which concepts and values an answer needs, and which passages support it.
- **Each filing's answers come from a separate agent,** which sees only the tools, its questions and the tools' guidance. It must give a final answer with citations.
- **Agents get the default install,** so BM25 only and no dense search. It is the harder setting, and the one every user has.
- **Answers are scored once.** A separate blind judge decides whether each answer's claims are supported by the evidence it cites and answer the question, without seeing the gold labels.

## Pass marks

**Required:**

| Check | Mark |
|---|---|
| Altered quotes, altered values and invented identifiers are refused | 100% |
| Citations in final answers pass an independent run of the checker | 100% |
| `fact_id` and passage IDs survive a simulated second fetch | 100% |
| Importing `checks/` loads no third-party package, and it fetches nothing | 100% |

**Measured, recorded whatever they are:**

| Metric | Target |
|---|---|
| Needed facts cited, by value | At least 0.80 |
| Questions citing at least one gold passage | At least 0.70 |
| Answers the blind judge finds supported and responsive | At least 10 of 12 |

A miss is recorded and not tuned away, because these questions are used once. It would mean agents should not yet be trusted with this kind of question unaided.

## Results

**Agents answered all 12 questions correctly, by every measure set in advance, and that result needs care.** Every citation verified, every gold fact and passage was found, and the blind judge passed every answer. Those questions are also easier than the score suggests, and the biggest weakness, unreadable tables, did not show up in the score.

### Marks

| Check | Result | Mark |
|---|---|---|
| Citations in final answers, on an independent run of the checker | 257 of 257 | 100% |
| Altered quotes, altered values and invented identifiers refused | All refused | 100% |
| `fact_id` and passage IDs survive a simulated second fetch | Yes, on Apple, while `evidence_id` changed | 100% |
| Importing `checks/` loads no third-party package, and it fetches nothing | Yes | 100% |
| Needed facts cited, by value | 43 of 43, 1.00 | At least 0.80 |
| Questions citing at least one gold passage | 12 of 12 | At least 0.70 |
| Answers the blind judge finds supported and responsive | 12 of 12 | At least 10 of 12 |

Agents used BM25 only, the default install. Each filing's two questions cost about 100,000 to 133,000 tokens of agent work.

### Why a perfect score should not be over-read

I checked the score because it looked too good.

- **The scorer does discriminate.** Against the other question's answer on the same filing, it finds 8 of 43 facts and 2 of 12 passages, and those questions do share some figures. Against another filing's answer, 0 of 257 citations verify.
- **Two answers read by hand held up.** I read J&J's and Art's-Way's against their gold labels. A claim that the filing does not say something was also true where I tested it: nothing in Art's-Way's filing says its credit line was renewed past its stated maturity. That is one claim, not a check of all of them.
- **The questions are easy in one specific way.** Several state what moved, and each was written after confirming that the filing's prose explains it. Questions whose explanation sits in a table were deliberately dropped, including one on J&J's cash. So this measures what agents do when the answer is reachable, and says nothing about noticing when it is not.
- **The gold facts are few and plain,** at 2 to 4 per question, so coverage has little room to fall.
- **The judge saw only what each answer cited,** so it could not catch a relevant fact the answer left out, and it said it could not fully test claims of silence.
- **Everyone involved is the same kind of AI model.** No person has read these answers, and my own reading of two of them is another AI check.
- **The sample is 12 questions on 6 filings.**

### What agents reported

Six agents worked separately and reported much the same problems, which are more useful than the score.

| Problem | Reported by | Status |
|---|---|---|
| **Tables come back with no text**, and the explanation is often in one. J&J's itemised expense list, Chevron's debt ratios, Home Depot's taxes paid and BofA's rate and volume table could not be read | All 6 | **Open, and the main gap** |
| A concept with only segment facts returned nothing and no explanation | J&J, Chevron, Home Depot, BofA | Fixed: `dimensional_only_concepts` |
| One number returned several times, using up `max_facts` | J&J, Home Depot, BofA, Art's-Way | Fixed: repeats left out and counted, and all still verify |
| Signs are XBRL's, not the statement's, so direction is easy to get wrong | Home Depot, Chevron, Art's-Way | Partly fixed: warned about in the tool description and guidance. `raw_text` shows the printed characters only on the Inline route, so it does not help on an extracted instance, which is what the live check used |
| Output is too large to read directly | All 6, in some form | Partly fixed: neighbouring passages are shorter. Still large |
| Suggested concept names can be irrelevant, such as `TradingSymbol` for `NetEarnings` | Home Depot, Art's-Way, BofA | Open |
| Short passages lose their period or segment, so one bullet can be mistaken for another | J&J, and the judge | Open |
| `heading_path` can be wrong for notes | Chevron | Open, and consistent with U3's heading precision of about 80% |

**These fixes came after scoring,** so no result above measures them. Recorded citations are still tested and still verify. A test also confirms the accepted `xbrl/` return value is unchanged, after I first added a field to it by mistake and the identity test caught it.

### What this does not cover

- **This route is not the live one.** Offline, facts always come from the Inline XBRL document. Against SEC, an extracted instance is preferred where one exists, so the agents' experience of `display_value` and `raw_text` differs from what a live agent would see.
- **The live check is one filing and one question.** On 2026-11-04, the evidence tool for Apple took its facts from the extracted instance `aapl-20260926_htm.xml`. The three R&D values match those from the Inline route, and the second passage returned is the filing's explanation. `display_value` was empty and `raw_text` held the plain number, as `presentation_observed` is there to show. `filing.verify_citations` then verified one of those facts and one passage quote against the same filing. A `fact_id` belongs to the document it was read from, so IDs from the two routes differ, and the 257 recorded citations hold on the offline route only.
- **Older filings were not tried.** All six have Inline XBRL. Before that, a filing has a different route or no facts, and passages alone return with a note.
- **Questions across filings or years are not covered,** beyond the comparatives inside one filing.
- **The question writer filtered some filing text by keyword.** I allowed this because search was not what its labels measured, but it means gold passages are what it found, not a complete set.
- **Dense search was not tried here,** because agents had BM25 only. Whether it would save them effort is unmeasured.
