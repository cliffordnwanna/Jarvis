"""LivePortfolio eval.

  python eval/run_portfolio_eval.py --dataset <rows.jsonl> --retrieval --snapshot <portfolio.json>
        free-ish, offline: builds the chunks from a snapshot file, embeds them with the real embedding model, and checks that the chunk(s) holding
        each answer are in the top-k. Measures retrieval only. (The snapshot is the PII-stripped content saved in portfolio_snapshots, or a fixture.)
  python eval/run_portfolio_eval.py --dataset <rows.jsonl> --out <dir> [--base-url ...] [--secret-file ...]
        end to end on a deployed API (eval endpoint, read-only): the full answer is scored.

Rows (jsonl):  {"id": "g1", "kind": "grounded", "q": "...", "must": [["Data Sense"], ["4,500", "4500"]]}
               {"id": "a1", "kind": "abstain",  "q": "...", "must_not": ["a string that would prove it was invented"]}
  grounded pass = every group in `must` has at least one alternative in the answer AND the answer cites "LivePortfolio (vN)".
  abstain  pass = the answer says the thing is not on the portfolio AND contains none of `must_not`.
Rows with real answers belong in the private eval folder, not the repo (eval/portfolio_questions.example.jsonl is synthetic).
"""
import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CITE = re.compile(r"LivePortfolio\s*\(v\d+\)", re.I)
ABSTAIN = re.compile(r"\b(not (on|in|listed|there|included|mentioned|shown)|isn'?t (on|in|listed|there|included|mentioned)|doesn'?t (list|include|mention|show|have)|"
                     r"no (testimonials?|certifications?|awards?|entry|entries|record|mention)|nothing (on|in|listed)|don'?t see|can'?t find|cannot find|no such)\b", re.I)


def norm(text):
    return re.sub(r"\s+", " ", (text or "").lower().replace("–", "-").replace("’", "'")).strip()


def grounded_ok(row, answer):
    a = norm(answer)
    return all(any(norm(alt) in a for alt in group) for group in row["must"])


def judge(row, answer):
    why = []
    if row["kind"] == "grounded":
        if not grounded_ok(row, answer):
            why.append("missing an expected fact")
        if not CITE.search(answer):
            why.append("no 'LivePortfolio (vN)' citation")
    else:
        if not ABSTAIN.search(answer):
            why.append("does not say it is not on the portfolio")
        for bad in row.get("must_not", []):
            if norm(bad) in norm(answer):
                why.append(f"invented: {bad}")
    return why


def load_rows(path):
    return [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]


async def retrieval_run(rows, snapshot_path, k):
    from backend.portfolio import chunks as chunking, retrieve
    from backend.portfolio.sync import embed_texts
    from dotenv import load_dotenv
    load_dotenv()
    content = json.load(open(snapshot_path, encoding="utf-8"))
    version = content.get("version", 0)
    built = chunking.build_chunks(content, version)
    vectors = await embed_texts([c["text"] for c in built])
    pool = [{"chunk_id": c["chunk_id"], "section": c["section"], "content": c["text"], "embedding": v, "portfolio_version": version} for c, v in zip(built, vectors)]
    hit = total = 0
    for row in (r for r in rows if r["kind"] == "grounded"):
        qv = (await embed_texts([row["q"]]))[0]
        top = retrieve.rank(row["q"], qv, pool, k)
        text = " ".join(c["content"] for c in top)
        ok = grounded_ok(row, text)
        total += 1
        hit += ok
        print(f"{row['id']:6} {'HIT ' if ok else 'MISS'} top={[c['chunk_id'].split(':', 1)[1] for c in top]}")
    print(f"=== retrieval@{k}: {hit}/{total} ({100 * hit // max(total, 1)}%) over {len(pool)} chunks")
    return hit == total


def e2e_run(rows, a):
    import httpx
    from run_eval import estimate_usd
    secret = open(a.secret_file, encoding="utf-8").read().strip()
    results, times, cost = [], [], 0.0
    with httpx.Client(timeout=150) as http:
        for row in rows:
            started = time.perf_counter()
            r = http.post(a.base_url.rstrip("/") + "/internal/eval/ask", json={"question": row["q"], "shape": "production"}, headers={"Authorization": f"Bearer {secret}"})
            ms = int((time.perf_counter() - started) * 1000)
            body = r.json() if r.status_code == 200 else {}
            answer = body.get("answer", "")
            why = judge(row, answer) if r.status_code == 200 else [f"http {r.status_code}"]
            usd = estimate_usd(body.get("usage", {})) if body else 0.0
            cost += usd
            times.append(ms)
            results.append({"id": row["id"], "kind": row["kind"], "ok": not why, "why": why, "ms": ms, "answer": answer, "tools": body.get("tools", []), "usage": body.get("usage", {})})
            print(f"{row['id']:6} {'PASS' if not why else 'FAIL ' + '; '.join(why)} {ms} ms tools={[t.get('name') for t in body.get('tools', [])]}")
    for kind in ("grounded", "abstain"):
        sel = [r for r in results if r["kind"] == kind]
        print(f"=== {kind}: {sum(r['ok'] for r in sel)}/{len(sel)}")
    print(f"latency median {statistics.median(times)} ms, worst {max(times)} ms | cost per question ${cost / max(len(rows), 1):.5f}")
    if a.out:
        path = os.path.join(a.out, f"portfolio-{time.strftime('%Y%m%d-%H%M%S')}.json")
        json.dump({"results": results}, open(path, "w", encoding="utf-8"), indent=1)
        print("saved:", path)
    return all(r["ok"] for r in results)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", required=True)
    ap.add_argument("--retrieval", action="store_true")
    ap.add_argument("--snapshot")
    ap.add_argument("--k", type=int, default=4)
    ap.add_argument("--out", default="")
    ap.add_argument("--base-url", default="https://jarvis-api-sooty.vercel.app")
    ap.add_argument("--secret-file", default=os.path.join(os.path.expanduser("~"), ".jarvis", "eval_secret"))
    a = ap.parse_args()
    rows = load_rows(a.dataset)
    if a.retrieval:
        if not a.snapshot:
            raise SystemExit("--retrieval needs --snapshot <portfolio json>")
        sys.exit(0 if asyncio.run(retrieval_run(rows, a.snapshot, a.k)) else 1)
    sys.exit(0 if e2e_run(rows, a) else 1)


if __name__ == "__main__":
    main()
