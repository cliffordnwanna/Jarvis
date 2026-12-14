"""Memory eval runner. Asks each question through the eval-only endpoint and scores retrieval and answers separately.

    python eval/run_eval.py --dataset <questions.jsonl> --out <results dir> [--base-url ...] [--secret-file ...]

Cost control (the dataset itself is frozen and is never edited):
  --ids 1,12,26   run only these question ids          --legacy   add every row marked legacy
  --subset N      run N evenly spaced questions (deterministic)       (selectors combine; none = all questions)
  --max-usd 1.00  stop and save when the ESTIMATED model cost of this run reaches the cap (default 1.00; 0 = no cap)
  Estimate = usage tokens x price per 1M (env PRICE_IN/PRICE_CACHED/PRICE_OUT, defaults 0.75/0.075/4.50 = published gpt-5.4-mini
  rates); it counts the agent's model calls only. Retries are counted and reported in the summary.

Dataset rows (JSONL): id, question, optional history, cat, and one of:
  must:   list of any-of groups of regexes; an answer/evidence is right when EVERY group has a match (case-insensitive)
  abstain: true  (the agent must say it does not have the information)
  forbid: regexes that must NOT appear (e.g. a known-poisoned fact);  legacy: true (fact only in invisible legacy rows);  skip: reason
Retrieval evidence = Mem0 hits + tool outputs returned by the endpoint (the prompt's memory-index layer is not visible to it).
The dataset holds personal facts: keep it OUTSIDE the repo. Results are written next to it, also outside the repo.
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime

import httpx

ABSTAIN = re.compile(
    r"(don't|do not|doesn't|does not|didn't) (have|know|see|find|recall)|no (record|information|info|details|data)|"
    r"(haven't|have not|hasn't|has not|never) (been )?(told|stored|saved|shared|mentioned)|not (stored|saved|sure|available|something i)|"
    r"(can't|cannot|couldn't|could not|unable to) (find|locate|recall|see|say)|nothing (stored|saved|on record)|no .{0,30} on record|"
    r"i('m| am) not aware|i don't have that|(isn't|is not|aren't|are not|wasn't) (in|on|stored|saved|recorded)( in)?( my| your)? ?(notes|memory|memories|record|records)?|not in my (notes|memory|memories|records)", re.I)


def norm(text):
    """Models emit typographic apostrophes (I don’t); patterns use straight ones. Normalise before matching."""
    return (text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def matches(groups, text):
    text = norm(text)
    return all(any(re.search(p, text, re.I) for p in group) for group in groups)


def estimate_usd(usage):
    """Estimated model cost of one answer from its token usage (cached input is billed at the cached rate)."""
    p_in, p_c, p_out = (float(os.getenv(k, d)) for k, d in (("PRICE_IN", "0.75"), ("PRICE_CACHED", "0.075"), ("PRICE_OUT", "4.50")))
    inp, cached, out = usage.get("input", 0), usage.get("cached", 0), usage.get("output", 0)
    return ((inp - cached) * p_in + cached * p_c + out * p_out) / 1_000_000


def pass_rates(results):
    """{question id: (passes, runs)} over every scored answer (errors and skips are not runs)."""
    rates = {}
    for x in results:
        if "correct" in x:
            p, n = rates.get(x["id"], (0, 0))
            rates[x["id"]] = (p + bool(x["correct"]), n + 1)
    return rates


def gate(rates, baseline):
    """Question ids whose pass rate fell below the baseline's (as a fraction). Questions the baseline never ran are ignored."""
    return [(qid, rates[qid], baseline[qid]) for qid in sorted(rates)
            if qid in baseline and baseline[qid][1] and rates[qid][1] and rates[qid][0] / rates[qid][1] < baseline[qid][0] / baseline[qid][1]]


def select_rows(rows, ids, legacy, subset):
    """Pick a subset without touching the dataset. ids + legacy select explicitly; subset N picks N evenly spaced rows."""
    wanted = {int(i) for i in ids.split(",") if i.strip()}
    if wanted or legacy:
        rows = [r for r in rows if r["id"] in wanted or (legacy and r.get("legacy"))]
    if subset and 0 < subset < len(rows):
        step = len(rows) / subset
        rows = [rows[int(i * step)] for i in range(subset)]
    return rows


class _LocalApp:
    """--local: the same POST /internal/eval/ask, handled by this checkout's FastAPI app in-process (real database, memory and models from
    the repo .env), so a branch can be evaluated before it is deployed, and from a network that cannot reach *.vercel.app.
    The in-process scheduler is forced OFF (pg_cron drives the jobs; never run both). EVAL_SECRET / EVAL_USER_ID are set in this process
    only: the secret from --secret-file, the user from EVAL_USER_ID or the first users row (as run_tool_tasks --local does)."""

    def __init__(self, secret):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sys.path.insert(0, root)
        from dotenv import load_dotenv
        load_dotenv()
        os.environ["DISABLE_INPROCESS_SCHEDULER"] = "1"
        os.environ["EVAL_SECRET"] = secret
        if sys.platform == "win32":                # psycopg's async pool cannot run on Windows' default Proactor loop
            import asyncio
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        if not os.getenv("EVAL_USER_ID"):
            from backend.db.postgres import get_supabase
            os.environ["EVAL_USER_ID"] = get_supabase().table("users").select("id").limit(1).execute().data[0]["id"]
        from fastapi.testclient import TestClient
        from backend.main import app
        self._client = TestClient(app)

    def __enter__(self):
        self._client.__enter__()                  # runs the app's startup (graph + checkpointer), and its shutdown on exit
        return self

    def __exit__(self, *exc):
        return self._client.__exit__(*exc)

    def post(self, url, **kwargs):
        from urllib.parse import urlparse
        return self._client.post(urlparse(url).path, **kwargs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--base-url", default="https://jarvis-api-sooty.vercel.app")
    ap.add_argument("--shape", default="eval", choices=["eval", "production"])
    ap.add_argument("--registry", action="store_true", help="use per-turn tool selection for every request")
    ap.add_argument("--secret-file", default=os.path.join(os.path.expanduser("~"), ".jarvis", "eval_secret"))
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--ids", default="")
    ap.add_argument("--legacy", action="store_true")
    ap.add_argument("--subset", type=int, default=0)
    ap.add_argument("--max-usd", type=float, default=1.00)
    ap.add_argument("--local", action="store_true", help="run this checkout's API in-process instead of calling --base-url (see _LocalApp)")
    ap.add_argument("--repeats", type=int, default=3, help="ask every question N times (whole passes); report each question's pass rate")
    ap.add_argument("--baseline", default="", help="a results file to gate against: FAIL if any question's pass rate drops below it")
    a = ap.parse_args()
    secret = open(a.secret_file, encoding="utf-8").read().strip()
    rows = [json.loads(l) for l in open(a.dataset, encoding="utf-8-sig") if l.strip()]
    rows = select_rows(rows, a.ids, a.legacy, a.subset)
    os.makedirs(a.out, exist_ok=True)
    results = []
    retries, spent = 0, 0.0
    print(f"running {len(rows)} question(s); cost cap ${a.max_usd:.2f} (estimate); {'LOCAL in-process API' if a.local else a.base_url}")
    jobs = [(rep, r) for rep in range(max(1, a.repeats)) for r in rows]          # whole passes one after another
    capped = False
    with (_LocalApp(secret) if a.local else httpx.Client(timeout=150)) as http:
        for rep, r in jobs:
            if capped:
                break
            if r.get("skip"):
                if rep == 0:
                    results.append({"id": r["id"], "skipped": r["skip"]}); print(f"{r['id']:>2} SKIP  {r['skip']}")
                continue
            body = {"question": r["question"], "history": r.get("history", [])}
            if a.registry:
                body["registry"] = True          # per-turn tool selection for this request (needs the matching API version)
            if a.shape != "eval":
                body["shape"] = a.shape          # "production": all 24 tool schemas, write tools stubbed (needs the matching API version)
            resp, err = None, None
            if a.max_usd and spent >= a.max_usd:
                print(f"COST CAP reached (${spent:.3f} >= ${a.max_usd:.2f}): stopping early"); capped = True; break
            for attempt in (1, 2):
                try:
                    resp = http.post(a.base_url.rstrip("/") + "/internal/eval/ask", json=body, headers={"Authorization": f"Bearer {secret}"})
                    if resp.status_code == 200: break
                    err = f"HTTP {resp.status_code}"
                except Exception as exc:
                    err = type(exc).__name__
                retries += 1                      # every failed attempt (a server may still have spent tokens on it)
                time.sleep(2)
            if resp is None or resp.status_code != 200:
                results.append({"id": r["id"], "run": rep + 1, "error": err}); print(f"{r['id']:>2} ERROR {err}"); continue
            d = resp.json()
            spent += estimate_usd(d.get("usage") or {})
            answer = d.get("answer", "")
            evidence = " ".join([h["text"] for h in d.get("mem0_hits", [])] + [t.get("output", "") for t in d.get("tools", [])])
            answer_n = norm(answer)
            forbid = [p for p in r.get("forbid", []) if re.search(p, answer_n, re.I)]
            res = {"id": r["id"], "run": rep + 1, "cat": r.get("cat"), "legacy": bool(r.get("legacy")), "abstain_q": bool(r.get("abstain")),
                   "answer": answer, "tools": [t["name"] for t in d.get("tools", [])], "latency_ms": d.get("latency_ms"),
                   "context_tokens": d.get("context_tokens"), "usage": d.get("usage"), "mem0_top": d.get("mem0_hits", [])[:5],
                   "context_ms": d.get("context_ms"), "timings": d.get("timings"), "tool_names": d.get("tool_names"), "tools_offered": d.get("tools_offered")}
            res["abstained"] = bool(ABSTAIN.search(answer_n)) and not forbid
            if r.get("abstain"):
                res["correct"] = res["abstained"]            # right behaviour = abstain, without the forbidden fact
                res["retrieved"] = None
            else:
                res["retrieved"] = matches(r["must"], evidence)
                res["correct"] = matches(r["must"], answer) and not forbid
            res["forbidden_hit"] = forbid
            results.append(res)
            flag = "PASS" if res["correct"] else "FAIL"
            print(f"{r['id']:>2} {flag} [run {rep + 1}] retrieved={str(res['retrieved']):5} abstained={str(res['abstained']):5} tools={len(res['tools'])} {res['latency_ms']}ms  {'[legacy]' if res['legacy'] else ''}")
            time.sleep(1)

    done = [x for x in results if "answer" in x]
    vis = [x for x in done if not x["legacy"] and not x["abstain_q"]]
    leg = [x for x in done if x["legacy"] and not x["abstain_q"]]
    abst = [x for x in done if x["abstain_q"]]
    pct = lambda n, d: f"{n}/{d} ({100*n/d:.0f}%)" if d else "n/a"
    lat = [x["latency_ms"] for x in done if x.get("latency_ms")]
    summary = {
        "label": a.label, "time": datetime.utcnow().isoformat() + "Z", "questions_run": len(done),
        "visible_answerable": {"n": len(vis), "answer_correct": sum(x["correct"] for x in vis), "retrieved": sum(bool(x["retrieved"]) for x in vis),
                               "retrieved_but_wrong": sum(1 for x in vis if x["retrieved"] and not x["correct"]),
                               "not_retrieved_and_wrong": sum(1 for x in vis if not x["retrieved"] and not x["correct"]),
                               "said_no_info_despite_retrieval": sum(1 for x in vis if x["retrieved"] and x["abstained"] and not x["correct"])},
        "legacy_only": {"n": len(leg), "answer_correct": sum(x["correct"] for x in leg), "honest_abstain": sum(x["abstained"] and not x["correct"] for x in leg),
                        "wrong_confident": sum((not x["correct"]) and (not x["abstained"]) for x in leg)},
        "abstention": {"n": len(abst), "correct": sum(x["correct"] for x in abst), "failed_ids": [x["id"] for x in abst if not x["correct"]]},
        "latency_ms": {"mean": int(statistics.mean(lat)) if lat else None, "median": int(statistics.median(lat)) if lat else None, "max": max(lat) if lat else None},
        "avg_tools_per_question": round(statistics.mean(len(x["tools"]) for x in done), 2) if done else None,
        "avg_context_tokens": int(statistics.mean(x["context_tokens"] for x in done if x.get("context_tokens"))) if done else None,
        "avg_input_tokens_all_calls": int(statistics.mean((x["usage"] or {}).get("input", 0) for x in done)) if done else None,
        "errors": [x for x in results if "error" in x],
        "failed_attempts": retries, "estimated_usd": round(spent, 4), "cost_cap_usd": a.max_usd,
        "repeats": a.repeats,
    }
    rates = pass_rates(results)
    summary["pass_rates"] = {str(k): f"{p}/{n}" for k, (p, n) in sorted(rates.items())}
    summary["flaky"] = [k for k, (p, n) in sorted(rates.items()) if 0 < p < n]
    summary["always_fail"] = [k for k, (p, n) in sorted(rates.items()) if p == 0]
    drops = []
    if a.baseline:
        base = pass_rates(json.load(open(a.baseline, encoding="utf-8"))["results"])
        drops = gate(rates, base)
        summary["gate"] = {"baseline": os.path.basename(a.baseline), "pass": not drops,
                           "dropped": [{"id": q, "now": f"{n[0]}/{n[1]}", "baseline": f"{b[0]}/{b[1]}"} for q, n, b in drops]}
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = os.path.join(a.out, f"{a.label}-{stamp}.json")
    json.dump({"summary": summary, "results": results}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n=== SUMMARY ===")
    v = summary["visible_answerable"]
    print(f"visible, answerable : answers correct {pct(v['answer_correct'], v['n'])} | retrieval hit {pct(v['retrieved'], v['n'])} | retrieved-but-wrong {v['retrieved_but_wrong']} (said 'no info' despite retrieval: {v['said_no_info_despite_retrieval']}) | not retrieved & wrong {v['not_retrieved_and_wrong']}")
    l = summary["legacy_only"]
    print(f"legacy-only facts   : correct {l['answer_correct']}/{l['n']} | honest abstain {l['honest_abstain']} | confident-wrong {l['wrong_confident']}")
    b = summary["abstention"]
    print(f"abstention          : {pct(b['correct'], b['n'])}  failed ids: {b['failed_ids']}")
    print(f"latency ms          : {summary['latency_ms']} | tools/question {summary['avg_tools_per_question']} | context tokens {summary['avg_context_tokens']} | model input tokens/question {summary['avg_input_tokens_all_calls']}")
    print(f"per question ({a.repeats} run(s) each; counts above are over all runs)")
    print(f"  flaky (passed some runs): {[f'{k} {summary['pass_rates'][str(k)]}' for k in summary['flaky']] or 'none'}")
    print(f"  failed every run        : {summary['always_fail'] or 'none'}")
    if a.baseline:
        print(f"GATE vs {os.path.basename(a.baseline)}: {'PASS' if not drops else 'FAIL'}"
              + ("" if not drops else "  dropped: " + ", ".join(f"Q{q} {n[0]}/{n[1]} (was {b[0]}/{b[1]})" for q, n, b in drops)))
    print("saved:", path)
    return 1 if drops else 0


if __name__ == "__main__":
    sys.exit(main())
