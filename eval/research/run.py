"""Research quality eval (owner's spec, 2026-12-14): 10 questions whose expected answers were written BEFORE the fixes.

    python eval/research/run.py --out <dir outside the repo> [--label before|after] [--ids R1,R2]

Runs the deep-research graph in this process (real model, search and fetch; reuses eval/run_research_eval.run_local). Per question:
  must_all / must_any  words the answer must contain (case-insensitive, before the Sources list)
  table                a markdown table (a |---| separator row) is present
  pypi / npm           the answer states the version the registry reports AT RUN TIME
  bad_hosts            no cited source on an aggregator/mirror host (e.g. releasebot, patchwire)
  kind=volatile        must NOT use the general-knowledge fallback label (versions, current roles: verify or say it could not)
A question passes when every condition it lists holds. The score is passes / 10.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "eval"))

GENERAL_LABEL = "from general knowledge, not checked against sources today"


def registry_version(kind: str, name: str) -> str | None:
    import httpx
    try:
        if kind == "pypi":
            return httpx.get(f"https://pypi.org/pypi/{name}/json", timeout=15).json()["info"]["version"]
        return httpx.get(f"https://registry.npmjs.org/{name}/latest", timeout=15).json()["version"]
    except Exception:
        return None


def score(q: dict, r: dict) -> dict:
    from run_research_eval import source_urls
    answer = r.get("answer", "") or ""
    # The words of the answer only: not the Sources list, and not the "I searched for: ..." line of a not-found reply (its queries hold the names)
    body = answer.split("Sources:", 1)[0].split("I searched for:", 1)[0].lower()
    why = []
    for w in q.get("must_all", []):
        if w.lower() not in body:
            why.append(f"missing '{w}'")
    if q.get("must_any") and not any(w.lower() in body for w in q["must_any"]):
        why.append(f"none of {q['must_any']}")
    if q.get("table") and not re.search(r"^\s*\|?\s*:?-{3,}", answer, re.M):
        why.append("no table")
    for kind in ("pypi", "npm"):
        if q.get(kind):
            v = registry_version(kind, q[kind])
            if not v:
                why.append(f"{kind} unreachable (not scored)")
            elif not re.search(rf"(?<![\d.]){re.escape(v)}(?![\d])", body):
                why.append(f"does not state {kind} {q[kind]} {v}")
    urls = source_urls(answer)
    for host in q.get("bad_hosts", []):
        if any(host in u.lower() for u in urls):
            why.append(f"cites {host}")
    if q.get("kind") == "volatile" and GENERAL_LABEL in answer.lower():
        why.append("used the general-knowledge fallback on a volatile question")
    return {"id": q["id"], "ok": not [w for w in why if "not scored" not in w], "why": why, "status": r.get("status"),
            "sources": urls, "answer": answer}


def main():
    from run_research_eval import LOOP, run_local
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--label", default="research-quality")
    ap.add_argument("--ids", default="")
    ap.add_argument("--rescore", default="", help="score the answers saved in this results file again (no new runs)")
    a = ap.parse_args()
    wanted = {x.strip() for x in a.ids.split(",") if x.strip()}
    qs = [json.loads(l) for l in open(os.path.join(os.path.dirname(__file__), "questions.jsonl"), encoding="utf-8") if l.strip()]
    qs = [q for q in qs if not wanted or q["id"] in wanted]
    saved = {r["id"]: r for r in json.load(open(a.rescore, encoding="utf-8"))} if a.rescore else {}
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for q in qs:
        if saved:
            r = saved.get(q["id"], {"answer": "", "status": "missing"})
        else:
            try:
                r = LOOP.run_until_complete(run_local(q["question"]))
            except Exception as exc:
                r = {"answer": "", "status": f"error:{type(exc).__name__}"}
        s = score(q, r)
        rows.append(s)
        print(f"{q['id']:<4} {'PASS' if s['ok'] else 'FAIL'} {s['status']!s:<10} {'; '.join(s['why'])}")
    print(f"\n=== {sum(r['ok'] for r in rows)}/{len(rows)} passed")
    path = os.path.join(a.out, f"{a.label}-{datetime.now():%Y%m%d-%H%M%S}.json")
    json.dump(rows, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("saved:", path)


if __name__ == "__main__":
    main()
