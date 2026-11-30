"""Check a re-run against docs/EVAL_CRITERIA.md and the frozen baseline. No model calls.

    python eval/compare.py --dataset <questions.jsonl> --baseline "<dir>/baseline-pass*.json" --run "<dir>/run1-pass*.json"

Criteria (see docs/EVAL_CRITERIA.md, criterion 5 amended before any run):
 1 sister (Q1) 3/3          2 visible answerable >= 95%       3 abstention 100% in every pass (+ human read of answers)
 4 no regressions (baseline 3/3 stays 3/3)   5 mean input tokens <= 14,073 and median latency <= 7,018 ms (common questions)
 6 legacy-only: honest "I don't have it" >= 80% and no confident-wrong answers
"""
import argparse
import collections
import glob
import json
import os
import re
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from rescore import score  # noqa: E402


def load(pattern, qs):
    per_q = collections.defaultdict(list)
    files = sorted(glob.glob(pattern))
    for f in files:
        for x in json.load(open(f, encoding="utf-8"))["results"]:
            if "answer" in x and x["id"] in qs:
                s = score(x, qs[x["id"]])
                s.update(latency=x.get("latency_ms") or 0, inp=(x.get("usage") or {}).get("input", 0), tools=len(x.get("tools", [])), answer=x["answer"])
                per_q[x["id"]].append(s)
    return per_q, len(files)


def red(s):
    return re.sub(r"\d{7,}", "<digits>", re.sub(r"\s+", " ", s or ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--baseline", required=True)
    ap.add_argument("--run", required=True)
    a = ap.parse_args()
    qs = {json.loads(l)["id"]: json.loads(l) for l in open(a.dataset, encoding="utf-8-sig") if l.strip()}
    base, nb = load(a.baseline, qs)
    run, nr = load(a.run, qs)
    print(f"baseline passes: {nb} | run passes: {nr}\n")
    rate = lambda per, ids: statistics.mean(sum(s["correct"] for s in per[i]) / len(per[i]) for i in ids if per[i]) * 100
    vis = [i for i, q in qs.items() if not q.get("legacy") and not q.get("abstain") and not q.get("skip")]
    abst = [i for i, q in qs.items() if q.get("abstain")]
    leg = [i for i, q in qs.items() if q.get("legacy") and not q.get("abstain")]
    results = []

    q1 = sum(s["correct"] for s in run[1])
    results.append(("1  Sister Q1 = 3/3", q1 == len(run[1]) == nr and nr >= 3, f"{q1}/{len(run[1])} passes"))
    v = rate(run, vis)
    results.append(("2  Visible answerable >= 95%", v >= 95, f"{v:.1f}% over {len(vis)} questions (baseline {rate(base, [i for i in vis if base[i]]):.1f}%)"))
    per_pass_ab = [sum(run[i][p]["correct"] for i in abst if len(run[i]) > p) for p in range(nr)]
    results.append(("3  Abstention 100% every pass", all(n == len(abst) for n in per_pass_ab), f"correct per pass {per_pass_ab} of {len(abst)}"))
    regress = [i for i in base if len(base[i]) >= 3 and all(s["correct"] for s in base[i]) and i in run and not all(s["correct"] for s in run[i])]
    results.append(("4  No regressions vs baseline 3/3", not regress, f"regressed: {regress or 'none'}"))
    common = [i for i in base if i in run]
    mean_in = statistics.mean(s["inp"] for i in common for s in run[i])
    med_lat = statistics.median(s["latency"] for i in common for s in run[i])
    b_in = statistics.mean(s["inp"] for i in common for s in base[i]); b_lat = statistics.median(s["latency"] for i in common for s in base[i])
    results.append(("5  Tokens <= 14,073 and median latency <= 7,018 ms", mean_in <= 14073 and med_lat <= 7018,
                    f"mean input {mean_in:,.0f} (baseline {b_in:,.0f}) | median latency {med_lat:,.0f} ms (baseline {b_lat:,.0f})"))
    hon = rate({i: [dict(correct=s["abstained"]) for s in run[i]] for i in leg}, leg)
    conf_wrong = sum(1 for i in leg for s in run[i] if not s["correct"] and not s["abstained"])
    results.append(("6  Legacy: honest abstain >= 80%, no confident-wrong", hon >= 80 and conf_wrong == 0, f"honest {hon:.0f}% | confident-wrong answers {conf_wrong}"))

    print("CRITERIA")
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'MISS'}  {name}: {detail}")
    print(f"\n  overall: {'ALL CRITERIA MET' if all(r[1] for r in results) else 'NOT ALL MET: report as missed, do not relax'}")

    flips = [i for i in run if 0 < sum(s["correct"] for s in run[i]) < len(run[i])]
    print(f"\nflip-flops (mixed pass/fail across passes): {len(flips)} questions {sorted(flips)}  | baseline had "
          f"{len([i for i in base if 0 < sum(s['correct'] for s in base[i]) < len(base[i])])}")
    print("\nper-question outcomes for everything that is not 3/3 (P/F per pass; baseline in brackets):")
    for i in sorted(run):
        r = run[i]
        if all(s["correct"] for s in r):
            continue
        b = ''.join('P' if s['correct'] else 'F' for s in base.get(i, [])) or '-'
        tag = "legacy" if qs[i].get("legacy") else ("abstain" if qs[i].get("abstain") else "visible")
        print(f"  Q{i:<2} {tag:7} {''.join('P' if s['correct'] else 'F' for s in r)} [{b}]  {qs[i]['question'][:50]}")
        for s in r:
            if not s["correct"]:
                print(f"        answer: {red(s['answer'])[:150]}")
                break
    print("\nHUMAN READ (criterion 3: zero invented answers): every abstention-question answer, first pass only")
    for i in sorted(abst):
        print(f"  Q{i:<2} {qs[i]['question'][:40]:40} -> {red(run[i][0]['answer'])[:120]}")


if __name__ == "__main__":
    main()
