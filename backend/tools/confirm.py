"""Confirmed writes, enforced in code (not only by the prompt).

A write tool is called twice:
  1. without `confirmed`: nothing is written. The tool returns status "needs_confirmation", a preview and a draft_id (a hash of exactly what
     would be written). The model shows the preview and asks.
  2. with confirmed=true and that draft_id: the write happens only if
       * the draft_id still matches the arguments (the model cannot change the content after the owner agreed), and
       * the tool's needs_confirmation result for that draft is in the PREVIOUS assistant turn (between the owner's last two messages), and
       * the owner's latest message is a plain yes. Anything else ("no", "wait", "yes but change the title", a new request) cancels.
Used by chat and Telegram (same graph; `messages` is injected state). Voice's spoken read-back (Batch 6) uses the same rule on its own turns.
"""
from __future__ import annotations

import hashlib
import json
import re

NEEDS = "needs_confirmation"

_YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|ya|sure|ok|okay|alright|go ahead|go for it|do it|please do|confirm(ed)?|create it|make it|add it|save it|"
    r"send it|sounds good|that'?s (right|fine|good)|correct|perfect|y)\b"
    r"([\s,.!]*(please|thanks|thank you|go ahead|do it|create it|make it|add it|save it|send it|go on|sure|yes))*[\s,.!]*$", re.I)
_CHANGE = re.compile(r"\b(no|not|don'?t|wait|stop|cancel|but|change|instead|actually|except|hold on)\b", re.I)


def draft_id(kind: str, payload) -> str:
    """Stable id of exactly what would be written."""
    raw = json.dumps({"k": kind, "p": payload}, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def is_yes(text: str) -> bool:
    text = (text or "").strip()
    return bool(text) and len(text) <= 60 and bool(_YES.match(text)) and not _CHANGE.search(text)


def _text(m) -> str:
    c = getattr(m, "content", "")
    if isinstance(c, list):
        return " ".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in c)
    return str(c or "")


def _kind(m) -> str:
    return getattr(m, "type", "") or m.__class__.__name__.replace("Message", "").lower()


def approved(messages: list | None, tool_name: str, did: str) -> tuple[bool, str]:
    """(ok, reason). reason is a short instruction the model can act on when ok is False."""
    messages = messages or []
    humans = [i for i, m in enumerate(messages) if _kind(m) == "human"]
    if len(humans) < 2:
        return False, "No preview was shown yet. Call without confirmed to get a preview, show it and ask first."
    last, prev = humans[-1], humans[-2]
    shown = any(_kind(m) == "tool" and getattr(m, "name", None) == tool_name and did in _text(m) and NEEDS in _text(m)
                for m in messages[prev + 1:last])
    if not shown:
        return False, "This exact draft was not shown in your previous reply. Call without confirmed, show the new preview and ask again."
    if not is_yes(_text(messages[last])):
        return False, "The owner did not give a plain yes to the preview, so nothing was written. Do what his message asks instead."
    return True, ""


def preview(did: str, summary: dict, ask: str) -> dict:
    return {"status": NEEDS, "draft_id": did, "preview": summary,
            "say": f"Nothing has been created yet. Show the owner this preview and ask: \"{ask}\" Only after he says yes in his NEXT "
                   f"message, call again with confirmed=true and draft_id={did}, with the same arguments."}
