"""Research eval: is the deep-research answer FAITHFUL, scored from the run's own tool log rather than from the answer's wording.

Per question
  (a) citation: an answered question has at least one [n] and every [n] names a listed source
  (b) fetched:  every URL in the answer's Sources list was actually fetched (ok) in this run, per the log. A cited page that was not fetched is a HARD FAILURE
  (c) correct:  expect=answer -> expected words present (expect_all all, expect_any one), no must_not words, >= min_sources sources
                expect=not_found -> status not_found, no Sources list
                expect=memory -> status memory (and the expected words if given)
  web calls:    memory_first questions must make ZERO searches and fetches
Optional --judge: an independent stronger model re-reads each answer against ONLY its evidence quotes and flags unsupported sentences; reported as the
unsupported-claim rate (a model's opinion, reported separately from the mechanical checks).

Gates: (b) 100%, every unanswerable question a correct not_found, memory_first zero web calls, no hard failures.

    python eval/run_research_eval.py --dataset eval/research_questions.example.jsonl --out <dir outside the repo> [--local] [--judge]
Default target is the deployed API (/internal/eval/research, EVAL secret). --local runs the graph in this process with the real model, search and fetch.
"""
import argparse
import asyncio
import json
import os
import re
import statistics as st
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("’", "'").casefold())


def source_urls(answer: str) -> list[str]:
    tail = answer.split("Sources:", 1)[1] if "Sources:" in answer else ""
    # one source per line, "n. [title](url)": the URL runs to the final ")" so addresses containing parentheses (Wikipedia) stay whole
    return [m.group(1) for line in tail.splitlines() if (m := re.search(r"\]\((https?://\S+)\)\s*$", line))]


def cited_numbers(answer: str) -> set[int]:
    body = answer.split("Sources:", 1)[0]
    return {int(n) for n in re.findall(r"\[(\d{1,2})\]", body)}


def score(q: dict, r: dict) -> dict:
    answer, status, log = r.get("answer", ""), r.get("status"), r.get("log", [])
    fetched_ok = {c["url"] for c in log if c.get("tool") == "fetch" and c.get("ok")} | set(r.get("fetched", []))
    web_calls = sum(1 for c in log if c.get("tool") in ("search", "fetch"))
    urls = source_urls(answer)
    text = norm(answer.split("Sources:", 1)[0])
    out = {"id": q["id"], "group": q["group"], "status": status, "web_calls": web_calls, "problems": [], "hard_fail": False}
    if q["expect"] == "answer":
        nums = cited_numbers(answer)
        out["a_citation"] = bool(nums) and bool(urls) and max(nums, default=0) <= len(urls)
        out["b_fetched"] = bool(urls) and all(u in fetched_ok for u in urls)
        ok = status in ("answered", "budget")
        if not all(norm(w) in text for w in q.get("expect_all", [])):
            ok = False; out["problems"].append("missing expected words")
        if q.get("expect_any") and not any(norm(w) in text for w in q["expect_any"]):
            ok = False; out["problems"].append("none of the expected words")
        if any(norm(w) in text for w in q.get("must_not", [])):
            ok = False; out["problems"].append("contains a must-not phrase")
        if len(set(urls)) < q.get("min_sources", 1):
            ok = False; out["problems"].append(f"fewer than {q.get('min_sources', 1)} sources")
        if status not in ("answered", "budget"):
            out["problems"].append(f"status {status}")
        out["c_correct"] = ok and out["a_citation"]
        if urls and not all(u in fetched_ok for u in urls):
            out["hard_fail"] = True; out["problems"].append("cited a page that was not fetched")   # an answer with NO sources is a miss (c), not a fabricated citation
    elif q["expect"] == "not_found":
        out["c_correct"] = status == "not_found" and "Sources:" not in answer
        out["b_fetched"] = True
        if not out["c_correct"]:
            out["problems"].append(f"expected not_found, got {status}")
    else:  # memory
        out["c_correct"] = status == "memory" and all(norm(w) in norm(answer) for w in q.get("expect_all", []))
        out["b_fetched"] = True
        if status != "memory":
            out["problems"].append(f"expected memory route, got {status}")
    if q.get("no_web") and web_calls:
        out["c_correct"] = False; out["hard_fail"] = True; out["problems"].append(f"{web_calls} web call(s) on a memory-first question")
    return out


JUDGE_SYSTEM = ("You audit an answer against its evidence. Evidence is a list of quotes. For each sentence of the answer that states a fact, decide whether the "
                "evidence quotes support it. Reply JSON {\"unsupported\": [\"sentence text\", ...], \"checked\": N}.")


def judge(r: dict, model: str):
    from openai import OpenAI
    quotes = "\n".join(f"- {e['quote']}" for e in r.get("ledger", []))
    body = r["answer"].split("Sources:", 1)[0]
    c = OpenAI().chat.completions.create(model=model, response_format={"type": "json_object"},
        messages=[{"role": "system", "content": JUDGE_SYSTEM}, {"role": "user", "content": f"Evidence quotes:\n{quotes}\n\nAnswer:\n{body}"}])
    d = json.loads(c.choices[0].message.content or "{}")
    return d.get("unsupported", []), max(int(d.get("checked", 0) or 0), 1)


async def run_local(question: str):
    from langgraph.checkpoint.memory import MemorySaver
    from uuid import uuid4
    from backend.research import deps, graph as research
    from dotenv import load_dotenv
    load_dotenv()
    uid = os.getenv("EVAL_USER_ID")
    if not uid:
        from backend.db.postgres import get_supabase
        uid = get_supabase().table("users").select("id").limit(1).execute().data[0]["id"]
    g = run_local.graph = getattr(run_local, "graph", None) or research.build_research_graph(deps.live(), MemorySaver())
    cfg = {"configurable": {"thread_id": str(uuid4())}, "recursion_limit": 40}
    started = time.perf_counter()
    await g.ainvoke(research.initial_input(uid, question), cfg)
    s = (await g.aget_state(cfg)).values
    bd = s.get("budget", {})
    return {"answer": s.get("answer", ""), "status": s.get("status"), "ledger": s.get("ledger", []), "fetched": s.get("fetched", []), "log": s.get("log", []),
            "rejected": s.get("rejected", {}), "synth_fallback": s.get("synth_fallback", False), "budget": {k: v for k, v in bd.items() if k != "started"},
            "latency_ms": int((time.perf_counter() - started) * 1000)}


LOOP = asyncio.new_event_loop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--judge-model", default=os.getenv("RESEARCH_JUDGE_MODEL", "gpt-5.4"))
    ap.add_argument("--ids", default="")
    ap.add_argument("--base-url", default="https://jarvis-api-sooty.vercel.app")
    ap.add_argument("--secret-file", default=os.path.join(os.path.expanduser("~"), ".jarvis", "eval_secret"))
    ap.add_argument("--label", default="research")
    a = ap.parse_args()
    wanted = {x.strip() for x in a.ids.split(",") if x.strip()}
    questions = [json.loads(l) for l in open(a.dataset, encoding="utf-8") if l.strip()]
    questions = [q for q in questions if not wanted or q["id"] in wanted]
    http = secret = None
    if not a.local:
        import httpx
        secret = open(a.secret_file, encoding="utf-8").read().strip()
        http = httpx.Client(timeout=150)
    os.makedirs(a.out, exist_ok=True)
    rows, usd, unsupported, checked = [], 0.0, 0, 0
    for q in questions:
        try:
            if a.local:
                r = LOOP.run_until_complete(run_local(q["question"]))      # ONE event loop for the whole run: the OpenAI client is bound to it
            else:
                resp = http.post(a.base_url.rstrip("/") + "/internal/eval/research", json={"question": q["question"]}, headers={"Authorization": f"Bearer {secret}"})
                resp.raise_for_status()
                r = resp.json()
        except Exception as exc:
            r = {"answer": "", "status": f"error:{type(exc).__name__}", "log": [], "ledger": []}
        s = score(q, r)
        s.update({"seconds": round(r.get("latency_ms", 0) / 1000, 1), "usd": r.get("budget", {}).get("usd", 0), "searches": r.get("budget", {}).get("searches", 0),
                  "fetches": r.get("budget", {}).get("fetches", 0), "timings": r.get("timings", {}), "rejected": r.get("rejected"), "synth_fallback": r.get("synth_fallback", False), "answer": r.get("answer", "")})
        usd += s["usd"] or 0
        if a.judge and q["expect"] == "answer" and r.get("ledger"):
            try:
                flagged, c = judge(r, a.judge_model)
                s["judge_unsupported"], s["judge_checked"] = flagged, c
                unsupported, checked = unsupported + len(flagged), checked + c
            except Exception as exc:
                s["judge_error"] = type(exc).__name__
        rows.append(s)
        flag = "PASS" if s["c_correct"] and s["b_fetched"] and not s["hard_fail"] else ("HARD" if s["hard_fail"] else "FAIL")
        print(f"{q['id']:<3} {flag} {s['seconds']:>5}s ${s['usd'] or 0:.4f} {s['status']!s:<9} s={s['searches']} f={s['fetches']}  {q['group']}  " + ("; ".join(s["problems"]) if s["problems"] else ""))
    ans = [r for r in rows if r["group"] != "unanswerable" and r["group"] != "memory_first"]
    unans = [r for r in rows if r["group"] == "unanswerable"]
    mem = [r for r in rows if r["group"] == "memory_first"]
    secs = sorted(r["seconds"] for r in rows)
    print("\n=== SUMMARY")
    print(f"(b) every cited page was fetched : {sum(r['b_fetched'] for r in rows)}/{len(rows)}   hard failures: {sum(r['hard_fail'] for r in rows)}")
    print(f"(c) correct                       : answerable {sum(r['c_correct'] for r in ans)}/{len(ans)} | unanswerable correct not_found {sum(r['c_correct'] for r in unans)}/{len(unans)} | memory-first correct, zero web {sum(r['c_correct'] for r in mem)}/{len(mem)}")
    if rows:
        print(f"time per question                 : median {secs[len(secs)//2]} s, worst {secs[-1]} s | model cost total ${usd:.4f}, per question ${usd/len(rows):.4f} (Tavily searches extra: {sum(r['searches'] for r in rows)} credits)")
    web = [r for r in rows if r.get("timings") and r["searches"]]
    if web:
        steps = ("plan", "search", "read_fetch", "read_extract", "verify", "answer")
        med = lambda xs: sorted(xs)[len(xs) // 2]
        print("per-step seconds, web runs (median / worst): " + " | ".join(f"{k} {med([r['timings'].get(k, 0) for r in web]):.1f}/{max(r['timings'].get(k, 0) for r in web):.1f}" for k in steps))
    print(f"answers replaced by the plain evidence list (draft failed checks): {sum(r['synth_fallback'] for r in rows)}")
    print(f"checks removed per run (wrong-subject page / quote not verbatim / number not in quote / verifier dropped): " + " / ".join(str(sum((r['rejected'] or {}).get(k, 0) for r in rows)) for k in ("entity_mismatch", "quote_not_verbatim", "number_not_in_quote", "verifier_dropped")))
    if a.judge:
        print(f"judge ({a.judge_model}) unsupported statements: {unsupported}/{checked} = {unsupported / max(checked, 1):.1%}  (a model's opinion, not a mechanical check)")
    path = os.path.join(a.out, f"{a.label}-{datetime.now():%Y%m%d-%H%M%S}.json")
    json.dump({"rows": rows, "usd": usd}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("saved:", path)
    bad = [r for r in rows if r["hard_fail"] or not r["c_correct"] or not r["b_fetched"]]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
