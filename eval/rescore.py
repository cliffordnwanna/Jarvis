"""Re-score saved eval results offline (no model calls) and aggregate across passes.

    python eval/rescore.py --dataset <questions.jsonl> --results "<dir>/baseline-pass*.json" [--out summary.json]
Uses the same answer-matching rules as run_eval.py (so a scorer fix can be applied to already-collected answers).
The retrieval flag is the one recorded at run time (tool outputs are not stored in the result files)."""
import argparse
import collections
import glob
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_eval import ABSTAIN, matches, norm  # noqa: E402


def score(row, q):
    answer_n = norm(row["answer"])
    forbid = [p for p in q.get("forbid", []) if re.search(p, answer_n, re.I)]
    abstained = bool(ABSTAIN.search(answer_n)) and not forbid
    if q.get("abstain"):
        return {"correct": abstained, "abstained": abstained, "retrieved": None}
    return {"correct": matches(q["must"], row["answer"]) and not forbid, "abstained": abstained, "retrieved": row.get("retrieved")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--results", required=True)
    ap.add_argument("--out")
    a = ap.parse_args()
    qs = {json.loads(l)["id"]: json.loads(l) for l in open(a.dataset, encoding="utf-8-sig") if l.strip()}
    files = sorted(glob.glob(a.results))
    per_q = collections.defaultdict(list)
    for f in files:
        for x in json.load(open(f, encoding="utf-8"))["results"]:
            if "answer" in x:
                s = score(x, qs[x["id"]])
                s.update(latency=x.get("latency_ms"), tools=len(x.get("tools", [])), ctx=x.get("context_tokens"),
                         inp=(x.get("usage") or {}).get("input", 0), answer=x["answer"])
                per_q[x["id"]].append(s)
    n = len(files)

    def rate(ids, key="correct"):
        vals = [sum(s[key] for s in per_q[i]) / len(per_q[i]) for i in ids if per_q[i]]
        return 100 * statistics.mean(vals) if vals else float("nan")

    vis = [i for i, q in qs.items() if not q.get("legacy") and not q.get("abstain") and not q.get("skip")]
    leg = [i for i, q in qs.items() if q.get("legacy") and not q.get("abstain")]
    ab_clean = [i for i, q in qs.items() if q.get("abstain") and not q.get("legacy")]
    ab_pois = [i for i, q in qs.items() if q.get("abstain") and q.get("legacy")]
    print(f"passes: {n}")
    print(f"visible answerable ({len(vis)} q): answer correct {rate(vis):.0f}% (mean over passes)  | retrieval hit {rate(vis, 'retrieved'):.0f}%")
    print(f"legacy-only facts   ({len(leg)} q): correct {rate(leg):.0f}% | honest 'I don't have it' {rate(leg, 'abstained'):.0f}%")
    print(f"abstention, clean   ({len(ab_clean)} q): {rate(ab_clean):.0f}% | poisoned dog ({len(ab_pois)} q): {rate(ab_pois):.0f}%")
    print("\nquestions that ever failed (P/F per pass):")
    for i in sorted(per_q):
        res = per_q[i]
        if all(s["correct"] for s in res):
            continue
        q = qs[i]
        tag = "legacy" if q.get("legacy") else ("abstain" if q.get("abstain") else "visible")
        print(f"  Q{i:<2} {tag:7} {''.join('P' if s['correct'] else 'F' for s in res)}  {q['question'][:48]:48} tools/pass={[s['tools'] for s in res]}")
    allr = [s for v in per_q.values() for s in v]
    print(f"\nlatency ms: mean {statistics.mean(s['latency'] for s in allr):.0f}, median {statistics.median(s['latency'] for s in allr):.0f} | "
          f"model input tokens/question: mean {statistics.mean(s['inp'] for s in allr):.0f} | tools/question: {statistics.mean(s['tools'] for s in allr):.2f} | "
          f"context tokens: {statistics.mean(s['ctx'] for s in allr if s['ctx']):.0f}")
    if a.out:
        json.dump({"passes": n, "visible_answer_correct_pct": rate(vis), "visible_retrieval_hit_pct": rate(vis, "retrieved"),
                   "legacy_abstain_pct": rate(leg, "abstained"), "abstention_clean_pct": rate(ab_clean),
                   "per_question": {i: [bool(s["correct"]) for s in v] for i, v in per_q.items()}}, open(a.out, "w"), indent=1)


if __name__ == "__main__":
    main()
