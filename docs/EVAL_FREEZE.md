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

## Cost control (added after Run 3)
Measured over all 15 result files (465 answers): 6.12M input tokens (4.05M cached), 27.9k output tokens, about $2 in total,
roughly $0.17 per full 40-question pass at the published gpt-5.4-mini rates. `eval/run_eval.py` now has `--ids`, `--legacy`,
`--subset N` and `--max-usd` (default $1.00) and reports failed attempts and estimated cost. Use a subset for iteration and the full
40 once per candidate change.
