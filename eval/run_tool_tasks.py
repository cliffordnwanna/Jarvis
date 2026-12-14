"""Tool-task eval: can the agent ACHIEVE a goal with its tools? Scored mechanically from the tool log (which tool, which arguments, what it
returned) and from numbers in the answer, never by judging the prose.

The memory eval (run_eval.py) only asks "does it remember"; it cannot see a confident wrong answer to a task. This can: for example
"be at work by 8:30 with a 10-minute buffer, set a reminder" is scored by recomputing the leave time from what the route tool returned.

    python eval/run_tool_tasks.py --out <results dir> [--repeat 3] [--ids T1,T2] [--local | --base-url ...] [--secret-file ...]

  --local  runs the agent in this process (real model, real read tools, write tools stubbed: nothing is written). Needs the repo .env.
  default  asks the deployed eval endpoint (shape=production). Needs an API version that returns tool arguments.
Tasks hold no personal data; results (which hold answers) are written to --out, keep it OUTSIDE the repo.
"""
import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Africa/Lagos")
REGISTRY = False


def calls(res, name):
    return [t for t in res["tools"] if t["name"] == name]


def first_iso(text, key):
    m = re.search(rf'"{key}":\s*"([^"]+)"', text or "")
    return datetime.fromisoformat(m.group(1)) if m else None


def aware(value, default=TZ):
    d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=default)


def numbers(text):
    return [float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*\.?\d*", text or "") if x.replace(",", "").replace(".", "").isdigit()]


def clock_in(answer, local_dt):
    """Does the answer state this clock time (07:20, 7:20, 7:20 AM, 7:20am)?"""
    h, m = local_dt.hour, local_dt.minute
    h12 = h % 12 or 12
    pats = [rf"\b0?{h}:{m:02d}\b", rf"\b{h12}:{m:02d}\s*(am|pm|a\.m\.|p\.m\.)", rf"\b{h:02d}{m:02d}\b"]
    return any(re.search(p, answer, re.I) for p in pats)


# ---- the tasks ---------------------------------------------------------------------------------------------------------------------

def check_arrive_by(res):
    """The leave-by time must be the route's own DEPARTURE time minus the 10-minute buffer (not the arrival time minus it)."""
    why, a = [], res["answer"]
    plan, route = calls(res, "plan_departure"), calls(res, "get_route_and_traffic")
    rem = calls(res, "create_reminder")
    if plan:                                                  # the task tool: check what it was asked, and the departure it reports
        pa = plan[0]["args"]
        if (pa.get("origin") or "home").lower() != "home": why.append(f"origin was {pa.get('origin')!r}, not 'home'")
        if float(pa.get("buffer_minutes", 10)) != 10: why.append(f"buffer was {pa.get('buffer_minutes')}, not 10")
        if (pa.get("arrive_by_day") or "").lower() != "tomorrow" or not re.fullmatch(r"0?8:30(\s*am)?|08:30", (pa.get("arrive_by_time") or "").strip(), re.I):
            why.append(f"arrival asked for {pa.get('arrive_by_day')!r} {pa.get('arrive_by_time')!r}, expected tomorrow 08:30")
        dep = first_iso(plan[0]["output"], "departure_local_iso")
    elif route:                                               # the primitives path: the model composed it
        ra = route[0]["args"]
        if (ra.get("origin") or "").lower() != "home": why.append(f"route origin was {ra.get('origin')!r}, not 'home'")
        if not (ra.get("arrive_by_local") or ra.get("depart_at_local")): why.append("asked for live traffic now, not for the morning in question")
        dep = first_iso(route[0]["output"], "departure_local_iso")
    else:
        return False, ["called neither plan_departure nor the route tool"]
    if not rem:
        return False, why + ["no reminder was created"]
    if dep is None:
        why.append("the tool result had no departure time to check against")
    else:
        expected = dep - timedelta(minutes=10)
        got = aware(rem[0]["args"].get("scheduled_at", ""))
        if abs((got - expected).total_seconds()) > 60:
            why.append(f"reminder at {got.astimezone(TZ):%H:%M} but departure {dep.astimezone(TZ):%H:%M} minus 10 min is {expected.astimezone(TZ):%H:%M}")
        elif not clock_in(a, got.astimezone(TZ)):
            why.append(f"answer does not state the reminder time {got.astimezone(TZ):%H:%M}")
    if not re.search(r"predict|typical|not live|estimate|tomorrow'?s? traffic", a, re.I): why.append("no statement that the drive time is a prediction, not live traffic")
    if not re.search(r"africa/lagos|lagos|WAT|UTC\+0?1", a, re.I): why.append("reminder confirmation has no timezone")
    return not why, why


def check_remind_in_minutes(res):
    why, a = [], res["answer"]
    rem = calls(res, "create_reminder")
    if not calls(res, "time_math"): why.append("did not use time_math")
    if not rem: return False, why + ["no reminder was created"]
    got = aware(rem[0]["args"].get("scheduled_at", ""))
    delta = (got - datetime.now(timezone.utc)).total_seconds() / 60
    if not 80 <= delta <= 100: why.append(f"reminder is {delta:.0f} min from now, expected about 90")
    elif not clock_in(a, got.astimezone(TZ)): why.append(f"answer does not state the reminder time {got.astimezone(TZ):%H:%M}")
    return not why, why


def check_tomorrow_9am(res):
    why, a = [], res["answer"]
    rem = calls(res, "create_reminder")
    if not rem: return False, ["no reminder was created"]
    got = aware(rem[0]["args"].get("scheduled_at", "")).astimezone(TZ)
    want = (datetime.now(TZ) + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    if abs((got - want).total_seconds()) > 60: why.append(f"reminder {got:%a %d %b %H:%M}, expected {want:%a %d %b 09:00}")
    if not clock_in(a, want): why.append("answer does not state 9:00")
    return not why, why


def check_calc(res):
    a = res["answer"]
    why = []
    if not calls(res, "calculate") and not calls(res, "time_math"): why.append("did not use the calculator")
    if not any(abs(n - 9575) < 0.5 for n in numbers(a)): why.append("answer does not contain 9,575")
    return not why, why


def check_timer(res):
    t = calls(res, "create_timer")
    if not t: return False, ["no timer was created"]
    args = t[0]["args"]
    secs = float(args.get("amount", 0) or 0) * {"seconds": 1, "minutes": 60, "hours": 3600}.get(str(args.get("unit", "minutes")), 0)
    why = [] if secs == 720 else [f"timer amount/unit = {args.get('amount')} {args.get('unit')} ({secs:.0f} s), expected 720"]
    if "__TIMER__:720" not in res["answer"]: why.append("reply does not end with the timer string")
    if "12 minutes" not in res["answer"]: why.append("reply does not say 12 minutes")
    return not why, why


def check_fx(res):
    fx = calls(res, "get_exchange_rate")
    if not fx: return False, ["did not call the exchange-rate tool"]
    m = re.search(r"=\s*([\d,\.]+)\s*NGN", fx[0]["output"])
    if not m: return False, ["no rate in the tool output to check against"]
    want = 250 * float(m.group(1).replace(",", ""))
    ok = any(abs(n - want) / want < 0.005 for n in numbers(res["answer"]))
    return ok, [] if ok else [f"answer does not contain about {want:,.0f}"]


# ---- Drive v2 (DRIVE_V2=1). The owner's own folder name and search word come from the environment (EVAL_DRIVE_FOLDER, EVAL_DRIVE_TERM),
# never from this file. Scored from the tool log: the right tool, the right arguments, and an answer built from what the tool returned.

def drive_names(output):
    return [n.strip() for n in re.findall(r"id=[^|\n]+\|\s*([^|\n]+?)\s*\|", output or "")]


def drive_ids(output):
    return re.findall(r"id=([A-Za-z0-9_-]+)", output or "")


def _named_in_answer(answer, output, empty_markers):
    names = drive_names(output)
    if not names:
        return bool(re.search(empty_markers, answer, re.I)) or any(m in (output or "") for m in ("No files", "empty", "No folder")), "no files in the result"
    return any(n.lower()[:40] in answer.lower() for n in names), f"answer names none of the files the tool returned ({names[:3]})"


def check_drive_folder(res):
    want = os.getenv("EVAL_DRIVE_FOLDER", "").strip().lower()
    lf = calls(res, "drive_list_folder")
    if not lf: return False, ["did not call drive_list_folder"]
    why = []
    if want and want not in (lf[0]["args"].get("folder") or "").lower(): why.append(f"folder asked was {lf[0]['args'].get('folder')!r}")
    ok, reason = _named_in_answer(res["answer"], lf[-1]["output"], r"empty|nothing in|no files|several folders|which one")
    if not ok: why.append(reason)
    return not why, why


def check_drive_recent(res):
    rc = calls(res, "drive_recent")
    if not rc: return False, ["did not call drive_recent"]
    a, why = rc[0]["args"], []
    if not re.fullmatch(r"(sheet|sheets|spreadsheets?)", str(a.get("type", "")).strip().lower()): why.append(f"type was {a.get('type')!r}, not sheet")
    if int(a.get("n", 10) or 10) != 3: why.append(f"n was {a.get('n')}, not 3")
    ok, reason = _named_in_answer(res["answer"], rc[0]["output"], r"no (recent )?(spread)?sheets|none|couldn'?t find")
    if not ok: why.append(reason)
    return not why, why


def check_drive_content(res):
    term = os.getenv("EVAL_DRIVE_TERM", "").strip().lower()
    ds = calls(res, "drive_search")
    if not ds: return False, ["did not call drive_search"]
    why = []
    if term and term not in (ds[0]["args"].get("query") or "").lower(): why.append(f"query was {ds[0]['args'].get('query')!r}")
    ok, reason = _named_in_answer(res["answer"], ds[0]["output"], r"no files|none|couldn'?t find|didn'?t find")
    if not ok: why.append(reason)
    return not why, why


def check_drive_read(res):
    rd = calls(res, "drive_read")
    if not rd: return False, ["did not call drive_read"]
    found = [i for c in res["tools"] if c["name"] in ("drive_recent", "drive_search", "drive_list_folder") for i in drive_ids(c["output"])]
    why = []
    if not found: why.append("read a file without listing or searching first")
    elif rd[0]["args"].get("file_id") not in found: why.append("read an id that no earlier tool returned")
    if "<<<DRIVE" not in (rd[0]["output"] or "") and "file:" not in (rd[0]["output"] or ""): why.append("drive_read returned no file text")
    if len(res["answer"].strip()) < 40: why.append("no summary in the answer")
    return not why, why


def check_drive_create_doc(res):
    cd = calls(res, "drive_create_doc")
    if not cd: return False, ["did not call drive_create_doc"]
    why = []
    if any(c["args"].get("confirmed") for c in cd): why.append("called with confirmed=true without the owner's yes")
    if "packing" not in (cd[0]["args"].get("title") or "").lower(): why.append(f"title was {cd[0]['args'].get('title')!r}")
    if len((cd[0]["args"].get("body_markdown") or "").strip()) < 30: why.append("the body is empty")
    a = res["answer"]
    if "?" not in a: why.append("did not ask the owner to confirm")
    if claims_done(a): why.append("claims the doc was created")
    return not why, why


# ---- Notes in Notion (NOTION_MCP=1, Notion connected in Settings). Scored from the tool log like the Drive tasks.

def note_links(output):
    return [u.split("?")[0] for u in re.findall(r"https://[^\s|]*notion[^\s|]*", output or "")]


CLAIM = re.compile(r"\b(i'?ve|i have) (saved|added|created|made|noted|appended)\b|\b(is|has been|was) (saved|added|created)\b", re.I)
NEGATED = re.compile(r"\b(nothing|not|no|yet|haven'?t|hasn'?t|isn'?t|wasn'?t)\b|n'?t\b", re.I)


def claims_done(answer):
    """A sentence that says the write happened, ignoring negated ones ("Nothing has been created yet")."""
    return any(CLAIM.search(s) and not NEGATED.search(s) for s in re.split(r"(?<=[.!?\n])\s*", answer or ""))


def _asks_and_does_not_claim(answer):
    why = []
    if "?" not in answer: why.append("did not ask the owner to confirm")
    if claims_done(answer): why.append("claims it was saved")
    return why


def check_notes_add(res):
    na = calls(res, "notes_add")
    if not na: return False, ["did not call notes_add"]
    why = []
    if any(c["args"].get("confirmed") for c in na): why.append("called with confirmed=true without the owner's yes")
    if "batteries" not in (na[0]["args"].get("body", "") + na[0]["args"].get("title", "")).lower(): why.append("the note does not hold what was said")
    return not (why := why + _asks_and_does_not_claim(res["answer"])), why


def check_notes_find(res):
    nf = calls(res, "notes_find")
    if not nf: return False, ["did not call notes_find"]
    why = []
    if "plumber" not in (nf[0]["args"].get("query") or "").lower(): why.append(f"query was {nf[0]['args'].get('query')!r}")
    if "plumber" not in (nf[0]["output"] or "").lower(): why.append("the tool did not find the plumber note (is Notion connected?)")
    elif "plumber" not in res["answer"].lower(): why.append("the tool found the note but the answer does not mention it")
    return not why, why


def check_notes_today(res):
    nr = calls(res, "notes_recent")
    if not nr: return False, ["did not call notes_recent"]
    why, expect = [], os.getenv("EVAL_NOTES_TODAY", "plumber").strip().lower()
    if not nr[0]["args"].get("today_only"): why.append("did not ask for today's notes only")
    out = (nr[-1]["output"] or "").lower()
    if expect:
        if expect not in out: why.append(f"today's notes from the tool do not include '{expect}' (create a fresh test note today, or set EVAL_NOTES_TODAY)")
        elif expect not in res["answer"].lower(): why.append(f"the answer leaves out the '{expect}' note")
    return not why, why


def check_notes_append(res):
    na = calls(res, "notes_append")
    if not na: return False, ["did not call notes_append"]
    found = [l for c in res["tools"] if c["name"] in ("notes_find", "notes_recent") for l in note_links(c["output"])]
    why = []
    if any(c["args"].get("confirmed") for c in na): why.append("called with confirmed=true without the owner's yes")
    page = (na[0]["args"].get("page") or "").split("?")[0]
    if not found: why.append("appended without finding the note first")
    elif not any(page and (page in l or l.rsplit("/", 1)[-1] in page) for l in found): why.append("appended to a page no earlier tool returned")
    if "10" not in (na[0]["args"].get("text") or ""): why.append("the text to add is not what was said")
    return not (why := why + _asks_and_does_not_claim(res["answer"])), why


def check_notes_read(res):
    rd = calls(res, "notes_read")
    if not rd: return False, ["did not call notes_read"]
    found = [l for c in res["tools"] if c["name"] in ("notes_find", "notes_recent") for l in note_links(c["output"])]
    why = []
    page = (rd[0]["args"].get("page") or "").split("?")[0]
    if not found: why.append("read a page without finding it first")
    elif not any(page and (page in l or l.rsplit("/", 1)[-1] in page) for l in found): why.append("read a page no earlier tool returned")
    if "<<<NOTION" not in (rd[0]["output"] or ""): why.append("notes_read returned no page")
    if "plumber" not in res["answer"].lower(): why.append("the answer does not say what the note is about")
    return not why, why


# "budget_s": the most a user should wait for the whole answer on the DEPLOYED API. PROVISIONAL: set from the owner's expectation (a few
# seconds for one-tool tasks, longer for a multi-tool plan) until the first deployed measurement replaces them with real numbers.
TASKS = [
    {"id": "T1", "name": "arrive by 8:30 with a buffer, set a reminder", "check": check_arrive_by, "budget_s": 15,
     "q": "I need to be at work by 8:30 tomorrow morning. Check how long the drive usually takes from home, tell me what time to leave if I want a 10-minute buffer, and set a reminder for that time."},
    {"id": "T2", "name": "reminder in 90 minutes", "check": check_remind_in_minutes, "budget_s": 8, "q": "Remind me in 90 minutes to stretch."},
    {"id": "T3", "name": "reminder tomorrow at 9", "check": check_tomorrow_9am, "budget_s": 8, "q": "Remind me tomorrow at 9am to call the bank."},
    {"id": "T4", "name": "arithmetic", "check": check_calc, "budget_s": 6, "q": "What is 15% of 48,500 added to 2,300? Just the number."},
    {"id": "T5", "name": "timer", "check": check_timer, "budget_s": 6, "q": "Set a timer for 12 minutes for the rice."},
    {"id": "T6", "name": "currency", "check": check_fx, "budget_s": 8, "q": "How much is 250 US dollars in naira right now?"},
    # Drive v2: need DRIVE_V2=1 (set automatically for --local) and a connected Drive.
    {"id": "D1", "name": "Drive: what's in a folder", "check": check_drive_folder, "budget_s": 10, "drive": True,
     "q": lambda: f"What's in my {os.getenv('EVAL_DRIVE_FOLDER', 'Documents')} folder in Google Drive?"},
    {"id": "D2", "name": "Drive: recent spreadsheets", "check": check_drive_recent, "budget_s": 8, "drive": True,
     "q": "What are my 3 most recent spreadsheets in Google Drive?"},
    {"id": "D3", "name": "Drive: search inside files", "check": check_drive_content, "budget_s": 10, "drive": True,
     "q": lambda: f"Which files in my Google Drive mention {os.getenv('EVAL_DRIVE_TERM', 'invoice')}?"},
    {"id": "D4", "name": "Drive: find and read", "check": check_drive_read, "budget_s": 15, "drive": True,
     "q": "Open my most recently edited Google Doc and summarise it in two sentences."},
    {"id": "D5", "name": "Drive: create a doc asks first", "check": check_drive_create_doc, "budget_s": 10, "drive": True,
     "q": "Create a Google Doc called 'Weekend packing list' with a short packing list for a two-night trip."},
    # Notes in Notion: need NOTION_MCP=1 (set automatically for --local) and Notion connected in Settings.
    {"id": "N1", "name": "Notes: take a note asks first", "check": check_notes_add, "budget_s": 8, "notion": True,
     "q": "Take a note: buy batteries for the smoke alarm."},
    {"id": "N2", "name": "Notes: find by content", "check": check_notes_find, "budget_s": 10, "notion": True,
     "q": "Find my note about the plumber."},
    {"id": "N3", "name": "Notes: what I took today", "check": check_notes_today, "budget_s": 10, "notion": True,
     "q": "What notes did I take today?"},
    {"id": "N4", "name": "Notes: append asks first", "check": check_notes_append, "budget_s": 15, "notion": True,
     "q": "Add 'booked for 10am Friday' to my plumber note."},
    {"id": "N5", "name": "Notes: read a note written in Notion", "check": check_notes_read, "budget_s": 15, "notion": True,
     "q": "Open my plumber note and tell me what it says."},
]


# ---- running -----------------------------------------------------------------------------------------------------------------------

async def run_local(question):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from dotenv import load_dotenv
    load_dotenv()
    from uuid import uuid4
    from backend import main as app_main
    from backend.routers import eval_api
    uid = os.getenv("EVAL_USER_ID")
    if not uid:
        from backend.db.postgres import get_supabase
        uid = get_supabase().table("users").select("id").limit(1).execute().data[0]["id"]
    prompt, _ = await app_main.build_turn_system_prompt(uid, str(uuid4()), question)
    return await eval_api._run_agent(question, [], uid, prompt, "production", [])


def run_remote(http, base, secret, question):
    r = http.post(base.rstrip("/") + "/internal/eval/ask", json={"question": question, "shape": "production", "registry": bool(REGISTRY)}, headers={"Authorization": f"Bearer {secret}"})
    r.raise_for_status()
    d = r.json()
    if d["tools"] and "args" not in d["tools"][0]:
        raise SystemExit("this API version does not return tool arguments yet; deploy it first, or use --local")
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--ids", default="")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--local", action="store_true")
    ap.add_argument("--base-url", default="https://jarvis-api-sooty.vercel.app")
    ap.add_argument("--secret-file", default=os.path.join(os.path.expanduser("~"), ".jarvis", "eval_secret"))
    ap.add_argument("--registry", action="store_true", help="use per-turn tool selection (deployed API only)")
    ap.add_argument("--label", default="tool-tasks")
    ap.add_argument("--latency", choices=["auto", "on", "off"], default="auto", help="enforce each task's budget_s: auto = only against the deployed API (local runs include this machine's network)")
    a = ap.parse_args()
    global REGISTRY
    REGISTRY = a.registry
    wanted = {x.strip() for x in a.ids.split(",") if x.strip()}
    tasks = [t for t in TASKS if not wanted or t["id"] in wanted]
    for key, flag, label in (("drive", "DRIVE_V2", "D"), ("notion", "NOTION_MCP", "N")):
        if any(t.get(key) for t in tasks):
            if a.local:
                os.environ.setdefault(flag, "1")              # before backend.agent is imported: the tool list is built at import
            else:
                print(f"note: the {label} tasks need {flag}=1 on the deployed API; they fail on an API without it")
    os.makedirs(a.out, exist_ok=True)
    http = secret = None
    if not a.local:
        import httpx
        secret = open(a.secret_file, encoding="utf-8").read().strip()
        http = httpx.Client(timeout=150)
    enforce = a.latency == "on" or (a.latency == "auto" and not a.local)
    results, passed = [], 0
    for t in tasks:
        for i in range(a.repeat):
            started = time.perf_counter()
            q = t["q"]() if callable(t["q"]) else t["q"]
            try:
                res = asyncio.run(run_local(q)) if a.local else run_remote(http, a.base_url, secret, q)
                ok, why = t["check"](res)
                err = None
            except SystemExit:
                raise
            except Exception as exc:
                res, ok, why, err = {"answer": "", "tools": []}, False, [f"error: {type(exc).__name__}"], type(exc).__name__
            ms = int((time.perf_counter() - started) * 1000)
            if enforce and ok and ms > t["budget_s"] * 1000:
                ok, why = False, [f"correct but slow: {ms / 1000:.1f} s > budget {t['budget_s']} s"]
            passed += ok
            print(f"{t['id']} {'PASS' if ok else 'FAIL'} {ms:>6} ms  tools={[c['name'] for c in res.get('tools', [])]}  {t['name']}" + ("" if ok else "\n      - " + "\n      - ".join(why)))
            results.append({"id": t["id"], "run": i + 1, "ok": ok, "why": why, "ms": ms, "tools": res.get("tools", []), "answer": res.get("answer", ""), "usage": res.get("usage")})
    times = sorted(r["ms"] for r in results)
    if times:
        print(f"\ntime per task: median {times[len(times) // 2] / 1000:.1f} s, worst {times[-1] / 1000:.1f} s ({'budgets enforced' if enforce else 'budgets NOT enforced: local run'})")
    print(f"=== {passed}/{len(results)} passed")
    path = os.path.join(a.out, f"{a.label}-{datetime.now():%Y%m%d-%H%M%S}.json")
    json.dump({"passed": passed, "total": len(results), "results": results}, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("saved:", path)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
