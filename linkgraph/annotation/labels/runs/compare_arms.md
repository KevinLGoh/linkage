# Extraction arms

Live rules: extract/rules.py sha256 43a7666fdbd1. Precision and recall cover named customers and suppliers; status and exposure are judged on matched links; all roles recall adds partners, competitors, parents and subsidiaries named in prose, which only the model arms and the newest rules for rivals and partners target. Unweighted cells give counts; weighted ones weight each row by its stratum's pool. Rows is the labelled passage rows an arm answered.

## relations_dev

167 of 167 rows labelled.

| Arm | Rows | Precision | Recall | Precision, weighted | Recall, weighted | Status | Exposure | All roles recall | All roles, weighted |
|---|---|---|---|---|---|---|---|---|---|
| rules, live | 157/157 | 99% (127/128) | 95% (127/134) | 99% | 93% | 98% (124/127) | 100% (124/124) | 91% (127/140) | 28% |
| rules, frozen | 157/157 | 99% (127/128) | 95% (127/134) | 99% | 93% | 89% (113/127) | 66% (82/124) | 91% (127/140) | 28% |
| rules, baseline | 147/157 | 96% (68/71) | 51% (68/134) | 94% | 34% | 84% (57/68) | 63% (41/65) | 49% (68/140) | 10% |
| rules, with tables | 157/157 | 97% (97/100) | 72% (97/134) | 96% | 47% | 89% (86/97) | 63% (59/94) | 69% (97/140) | 14% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba (older code) | 157/157 | 69% (125/180) | 93% (125/134) | 43% | 96% | 82% (102/125) | 94% (115/122) | 90% (126/140) | 29% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba_gpt-6-luna_code-ec04f5aff621.verified (older code) | 157/157 | 80% (105/131) | 78% (105/134) | 49% | 86% | 81% (85/105) | 96% (98/102) | 75% (105/140) | 26% |
| llm_relations_v1_gpt-6-luna_code-6cafe492eecb | 157/157 | 50% (120/238) | 90% (120/134) | 7% | 89% | 72% (86/120) | 79% (92/117) | 89% (124/140) | 64% |
| rules_gpt-6-luna_code-eefdb9da21c0.verified (older code) | 157/157 | 100% (107/107) | 80% (107/134) | 100% | 83% | 81% (87/107) | 100% (104/104) | 76% (107/140) | 25% |

EX-21, 10 labelled list(s): line count within 14%, exact on 6; subsidiaries read within 6%, exact on 7.

## relations_holdout

103 of 103 rows labelled.
The rules have been scored on this sheet once already, so a rules row here is no longer unbiased; model arms have never seen it and still are (hybrid runs embed the rules, so only while the rules are unchanged since).

| Arm | Rows | Precision | Recall | Precision, weighted | Recall, weighted | Status | Exposure | All roles recall | All roles, weighted |
|---|---|---|---|---|---|---|---|---|---|
| rules, live (scored before) | 98/98 | 100% (57/57) | 95% (57/60) | 100% | 98% | 100% (57/57) | 89% (51/57) | 91% (73/80) | 70% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba (older code) | 98/98 | 58% (56/97) | 93% (56/60) | 59% | 98% | 80% (45/56) | 93% (50/54) | 90% (72/80) | 62% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba_gpt-6-luna_code-ec04f5aff621.verified (older code) | 98/98 | 69% (53/77) | 88% (53/60) | 67% | 96% | 85% (45/53) | 92% (49/53) | 84% (67/80) | 60% |
| llm_relations_v1_gpt-6-luna_code-6cafe492eecb | 98/98 | 47% (56/118) | 93% (56/60) | 29% | 99% | 91% (51/56) | 89% (48/54) | 92% (74/80) | 71% |
| rules_gpt-6-luna_code-eefdb9da21c0.verified (scored before) (older code) | 98/98 | 100% (42/42) | 70% (42/60) | 100% | 84% | 88% (37/42) | 95% (40/42) | 52% (42/80) | 48% |

EX-21, 5 labelled list(s): line count within 7%, exact on 2; subsidiaries read within 7%, exact on 1.

## relations_fresh

113 of 113 rows labelled.
extract/rules.py changed since the rules were frozen on this sheet: only "rules, frozen" is an unbiased rules score here, and hybrid runs embed the live rules.
A model run marked "code changed since the freeze" ran under code changed after this sheet was frozen; the unmarked runs are its unbiased model scores.
A run marked "chosen after scoring" was picked after other arms had been scored on this sheet, so its score is provisional until a new draw confirms it.

| Arm | Rows | Precision | Recall | Precision, weighted | Recall, weighted | Status | Exposure | All roles recall | All roles, weighted |
|---|---|---|---|---|---|---|---|---|---|
| rules, live (changed since the freeze) | 108/108 | 69% (61/88) | 73% (61/83) | 56% | 58% | 97% (59/61) | 71% (41/58) | 62% (61/98) | 18% |
| rules, frozen | 108/108 | 64% (57/89) | 69% (57/83) | 52% | 56% | 88% (50/57) | 69% (37/54) | 58% (57/98) | 18% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba | 108/108 | 58% (73/126) | 88% (73/83) | 37% | 83% | 86% (63/73) | 74% (52/70) | 77% (75/98) | 35% |
| hybrid_relations_batch_v1_gpt-6-luna_code-ace7ec110cba_gpt-6-luna_code-ec04f5aff621.verified (chosen after scoring) | 108/108 | 75% (72/96) | 87% (72/83) | 50% | 83% | 72% (52/72) | 74% (51/69) | 74% (73/98) | 26% |
| llm_relations_v1_gpt-6-luna_code-6cafe492eecb | 108/108 | 45% (76/168) | 92% (76/83) | 6% | 91% | 84% (64/76) | 92% (61/66) | 85% (83/98) | 41% |
| rules_gpt-6-luna_code-eefdb9da21c0.verified | 108/108 | 93% (54/58) | 65% (54/83) | 91% | 54% | 65% (35/54) | 67% (34/51) | 55% (54/98) | 17% |
| rules_improved_code-43a7666fdbd (chosen after scoring) | 108/108 | 69% (61/88) | 73% (61/83) | 56% | 58% | 97% (59/61) | 71% (41/58) | 62% (61/98) | 18% |

EX-21, 5 labelled list(s): line count within 6%, exact on 1; subsidiaries read within 12%, exact on 2.
