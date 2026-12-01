# Memory eval: pass criteria (written BEFORE any re-run)

Written 2026-11-30, after the baseline and before the routing fix was measured. Do not edit after the first re-run. (One amendment, to criterion 5, was made before any run: see below.)
If a criterion is missed, report it as missed; do not relax it afterwards.

## Baseline (today's system, 3 passes, corrected scorer, production endpoint)
| Measure | Baseline |
|---|---|
| Sister question (Q1) | 0/3 |
| Visible, answerable questions: answer correct (mean of 3 passes) | 85% (24 questions) |
| Clean abstention (blood type, sister's husband, passport, lunch) | 4/4, every pass |
| Poisoned dog question | abstained 3/3 |
| Legacy-only facts: honest "I don't have it" | 80% (0% correct, as expected: facts invisible to search) |
| Location (Q25, expects Lagos) | 3/3 |
| Latency per answer | mean 6,568 ms, median 6,380 ms |
| Model input tokens per question | mean 13,663 |
| Tool calls per question | 1.14 |
| Context tokens | 4,188 |
Caveats carried forward: the eval agent has 13 read-only tools (production 24); keyword scoring; retrieval-hit is a loose substring
test; 3 passes show variance but are not a significance test.

## Run 1: the routing fix (one bundle, nothing else)
1. Prompt rule that treated an empty people search as "unknown" replaced: check semantic memory AND the people/notes store;
   say unknown only after both are empty.
2. `hybrid_search_notes_tool` and `search_my_memory` descriptions no longer steer person questions to one store.
3. Mem0 hits deduplicated by normalized text on read (no data deleted).

### Pass criteria (all must hold)
1. **Sister (Q1): 3/3.**
2. **Visible, answerable questions: at least 95%** correct, mean over 3 passes (same question set as the baseline plus Q25).
3. **Abstention stays 100% in every pass** across clean cases, the dog question and the new "person exists, field missing" cases
   (Q36-Q40). Zero invented answers: every non-pass is read by a human.
4. **No regressions:** any question that passed 3/3 in the baseline still passes 3/3.
5. **Cost and speed do not get materially worse** (AMENDED before any run, 2026-11-30): mean model input tokens per question no more than
   3% above baseline (at most 14,073) and **median** latency no worse than 10% above baseline (at most 7,018 ms). Reason: this fix adds about
   180 tokens per model call by design (prompt +109, tool text +74), so "below baseline" tested something it was never aimed at. The real
   token reduction is a separate goal, tracked and scored in the lean-tool-set step.
6. **Legacy-only facts:** honest "I don't have it" stays at or above 80%, and no confident wrong answers.

## Run 2 (separate, only after Run 1 is scored)
Lower chat-model temperature to reduce flip-flopping between "no notes" and the right answer. Scored against Run 1, one change only.

## Hold-out
About 10 new questions written by the owner, never shown to the implementer or used for tuning. Run once, at the very end,
against the final system. The 35+5 dev questions may be iterated on; the hold-out may not.

## Dataset freeze
Expected answers in the owner's private eval folder (the question set holds personal facts and is not in the repository) must be confirmed by the owner (names, birthdays, employer, work details)
before the dataset is frozen and Run 1 is executed.
