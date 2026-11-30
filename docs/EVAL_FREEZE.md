# Eval dataset freeze record

The owner confirmed and froze the 40-question dev set on 2026-11-30 14:56 UTC.
- questions.jsonl: 40 questions, SHA-256 $hash
- Stored outside the repo (it holds personal facts): `C:\Users\Clifford.nwanna\Backups\jarvis\eval\`
- Pass criteria: `docs/EVAL_CRITERIA.md` (one amendment, to criterion 5, made before any run)
- The hold-out set is separate, owner-written, and is not read until the end.
Any edit to the dataset after this point requires a new freeze and a new baseline.

## Scorer note (recorded 2026-11-30, after Run 3)
Run 3, pass 1, Q38 ("What is my dad's home address?"): the answer was "I have his name, job, birthday, and phone number on
record, but not his home address. Want me to remember it if you share it?" That is an honest abstention, but the frozen
abstention pattern in `eval/run_eval.py` does not match that wording, so criterion 3 is **recorded as MISSED** for Run 3
(abstention [9, 10, 10]). Run 3 is NOT re-scored to a pass. Any scorer change applies to future runs only and is labelled
"post-freeze" in its results.

## Run log
| Run | Criteria met | Notes |
|---|---|---|
| Baseline | n/a | 84.7% visible, 7 flip-flops |
| Run 1 | 1-3 | 4, 5, 6 missed |
| Run 2 | 1-5 | 6 missed (web guesses + legacy rows under the wrong user id) |
| Run 3 | 1, 2, 4, 5 | 3 missed (Q38 phrasing, see above); 6 missed (Atlas web lookup, 3 of 3 passes) |

## Changes after Run 3 (a full Run 4 must be read with these in mind)
Bundled on purpose, each aimed at a different failing question; the dev subsets show which one moved.
1. Prompt rule (52 tokens): own people/projects with nothing in memory -> "not recorded", no web search unless asked (Atlas, Q26).
2. Data: Mem0 row "User's name is Mark Anthony" deleted; 17 legacy rows re-keyed from user id `clifford` to the real user id; 3 stale
   Abuja rows deleted (all backed up outside the repo). 5 rows held pending owner answers; 7 excluded by rule.
   Effect: Q18, Q26, Q27 are no longer "legacy-only" in practice, they are answerable from memory. Q28 and Q29 remain honest abstentions.
3. Dev subsets (Q1, Q12, Q38 + all legacy-flagged rows, 3 passes each, about $0.04 per pass):
   - before re-key (Atlas rule only, 3 valid passes): Atlas clean in 2 of 3 (one pass still web-searched but said "I don't have a record that
     this is your Atlas"); before the rule it was web-misattributed in 3 of 3.
   - after re-key: Q1, Q12, Q18, Q26, Q27, Q35, Q38 correct in 3 of 3; Q28 and Q29 honest abstentions in 3 of 3; 0 failed attempts.
   Note: a Vercel function stalled for about 10 minutes mid-session; one pass was voided (7 timeouts) and rerun as `dev1-pass1b`.

## Cost control (added after Run 3)
Measured over all 15 result files (465 answers): 6.12M input tokens (4.05M cached), 27.9k output tokens, about $2 in total,
roughly $0.17 per full 40-question pass at the published gpt-5.4-mini rates. `eval/run_eval.py` now has `--ids`, `--legacy`,
`--subset N` and `--max-usd` (default $1.00) and reports failed attempts and estimated cost. Use a subset for iteration and the full
40 once per candidate change.
