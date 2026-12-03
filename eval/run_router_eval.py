"""Router eval: does backend/research/router.py send research questions to Deep and everything else to normal chat?

  python eval/run_router_eval.py                       # rules only (offline, free); ambiguous messages count as chat
  python eval/run_router_eval.py --nano                # ambiguous messages go to the real nano classifier
  python eval/run_router_eval.py --chat-only <jsonl>   # extra messages that must NEVER go to Deep (rows with "question" or "text"),
                                                       # e.g. the frozen 40 questions or real turns; keep those files OUTSIDE the repo
Gates: zero chat-labelled messages routed to deep (memory, tools, frozen 40); at least 90% of deep-labelled messages routed to deep.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.research import router  # noqa: E402


async def route_all(rows, use_nano):
    nano = memory = None
    if use_nano:
        from dotenv import load_dotenv
        load_dotenv()
        nano = router.nano_route
        from backend.research import deps
        uid = os.getenv("EVAL_USER_ID")
        if not uid:
            from backend.db.postgres import get_supabase
            uid = get_supabase().table("users").select("id").limit(1).execute().data[0]["id"]
        live = deps.live()
        memory = lambda q: live.memory(q, uid)         # the owner's real memory, read-only
    out = []
    for r in rows:
        route, reason = await router.decide(r["text"], nano, memory, timeout=15.0)
        out.append((r, route, reason))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=os.path.join(os.path.dirname(__file__), "router_messages.example.jsonl"))
    ap.add_argument("--nano", action="store_true")
    ap.add_argument("--chat-only", default="")
    a = ap.parse_args()
    rows = [json.loads(l) for l in open(a.dataset, encoding="utf-8-sig") if l.strip()]
    extra = []
    if a.chat_only:
        for l in open(a.chat_only, encoding="utf-8-sig"):
            if l.strip():
                d = json.loads(l)
                text = d.get("question") or d.get("text") or d.get("content")
                if text:
                    extra.append({"label": "chat", "text": text, "extra": True})
    results = asyncio.run(route_all(rows + extra, a.nano))
    bad_chat = [(r, why) for r, route, why in results if r["label"] == "chat" and route == "deep"]
    deep = [(r, route, why) for r, route, why in results if r["label"] == "deep"]
    missed = [(r, why) for r, route, why in deep if route != "deep"]
    for r, why in bad_chat:
        print(f"MISROUTE to deep ({why}): {r['text'][:100]}" + ("  [extra set]" if r.get("extra") else ""))
    for r, why in missed:
        print(f"MISSED research ({why}): {r['text'][:100]}")
    n_chat = sum(1 for r, _, _ in results if r["label"] == "chat")
    recall = (len(deep) - len(missed)) / max(len(deep), 1)
    print(f"\nmode: {'rules + nano for ambiguous' if a.nano else 'rules only (ambiguous = chat)'}")
    print(f"chat-labelled sent to deep: {len(bad_chat)} of {n_chat} (must be 0)   [extra chat-only rows: {len(extra)}]")
    print(f"deep recall: {len(deep) - len(missed)}/{len(deep)} = {recall:.0%} (need >= 90%)")
    ok = not bad_chat and recall >= 0.9
    print("GATE:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
