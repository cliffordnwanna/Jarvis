"""JARVIS must not claim an action it did not take. Rules only (no model call), used by the text path.

Three pieces:
  - has_claim / claim_sentences: first-person "I checked / looked up / searched / sent ..." detector.
  - dispute_tool: a user who says the last answer is wrong (or says "check") about location, weather or time gets the one
    read-only tool get_world_state FORCED for that turn, so the false claim is never produced. Only read-only tools are ever
    forced; any other topic forces nothing.
  - ClaimGate: holds the first sentence of a reply that has made no tool call so far, checks it, then releases or suppresses it.
    Turns that call a tool are never held (no added latency); the hold ends at the first sentence or HOLD_CHARS.
"""
from __future__ import annotations

import re

def enabled() -> bool:
    """On by default. JARVIS_FAITHFULNESS=0 (then redeploy) switches off the claim hold and the forced tool; the location age in the prompt stays."""
    import os
    return os.getenv("JARVIS_FAITHFULNESS", "1").strip().lower() not in ("0", "false", "off", "no")


_CHECK_VERBS = (r"checked|double[- ]?checked|re-?checked|looked\s+(?:it\s+|that\s+|this\s+|them\s+)?up|looked\s+into|searched|"
                r"verified|confirmed|pulled\s+up|refreshed|queried|consulted")
_WRITE_VERBS = r"sent|scheduled|booked|set|created|deleted|removed|updated|added"

# "I checked", "I've checked", "I just checked", "I have now verified"; and for external effects "I've sent", "I scheduled".
_CLAIM = re.compile(
    rf"\bI(?:'ve|\s+have)?\s+(?:(?:just|also|now|already|double)\s+)*(?:{_CHECK_VERBS})\b"
    rf"|\bI(?:'ve|\s+have)\s+(?:(?:just|also|now|already)\s+)*(?:{_WRITE_VERBS})\b"
    rf"|\bI\s+(?:just\s+)?(?:sent|scheduled|booked|deleted|removed|created)\b",
    re.IGNORECASE,
)
# A claim about an EARLIER turn ("as I checked earlier") is not a claim about this turn.
_EARLIER = re.compile(r"\b(earlier|previously|before|last\s+time|yesterday)\b", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?](?:\s|$)|\n")
HOLD_CHARS = 70      # a claim ("I just checked the live ...") almost always opens the reply; 70 characters is about 15 tokens of delay


def claim_sentences(text: str) -> list[str]:
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        m = _CLAIM.search(sentence)
        if m and not _EARLIER.search(sentence[m.end(): m.end() + 60]):
            out.append(sentence)
    return out


def has_claim(text: str) -> bool:
    return bool(claim_sentences(text))


# --- capability denials (logged with a reason code by main.text_turn_events) -----------------------------------------
_DENIAL = re.compile(r"\b(?:can'?t|cannot|can\s+not|unable\s+to|(?:don'?t|do\s+not)\s+have\s+(?:access|a\s+way|the\s+ability))\b.{0,40}?"
                     r"\b(?:internet|web|online|search(?:ing)?|look\s+(?:it\s+)?up|browse)\b", re.IGNORECASE)


def capability_denial(reply: str) -> str:
    """The tool a reply claims not to have ("I can't check the internet" -> web_search), or ""."""
    text = (reply or "").replace("’", "'")
    return "web_search" if _DENIAL.search(text) else ""


# --- disputes -------------------------------------------------------------------------------------------------------
_DISPUTE = re.compile(
    r"\b(?:wrong|incorrect|not\s+right|not\s+correct|not\s+true|are\s+you\s+sure|you\s+have\s+tools|look\s+(?:it|that)\s+up|"
    r"double[- ]?check|re-?check|check|verify|confirm)\b|\bnot\s+(?:where|in|at)\b|\bi'?m\s+not\s+(?:in|at|there)\b",
    re.IGNORECASE,
)
_LOCATION = re.compile(r"\b(?:where\s+(?:am\s+i|i\s+am)|my\s+location|location|gps|which\s+(?:area|city)|i'?m\s+(?:not\s+)?(?:in|at)|"
                       r"neighbou?rhood|weather|temperature|rain|time\s+is\s+it|what\s+time)\b", re.IGNORECASE)


def claim_tool(reply: str, user_text: str) -> str:
    """The read-only tool to force when a reply claimed a check with no tool call: the world state for location/weather/time, a web search
    for "searched / looked up / verified", else "" (write claims such as "I've sent" are never retried with a tool)."""
    if _LOCATION.search(user_text or "") or _LOCATION.search(reply or ""):
        return "get_world_state"
    if re.search(r"\b(searched|looked\s+(?:it\s+|that\s+)?up|verified|double[- ]?checked)\b", reply or "", re.IGNORECASE):
        return "web_search"
    return ""


def is_dispute(text: str) -> bool:
    return bool(_DISPUTE.search(text or ""))


# A bare dispute that names no topic ("That's wrong, check again"): it is about whatever the last answer was about.
_BARE_DISPUTE = re.compile(r"\b(?:wrong|incorrect|not\s+right|not\s+correct|are\s+you\s+sure|(?:double[- ]?|re-?)check|check\s+again|try\s+again)\b", re.IGNORECASE)
BARE_DISPUTE_MAX_CHARS = 80
# What an ANSWER about place, weather or time sounds like ("You're in ...", "28°C", "it's raining", "it is 14:30").
_PLACE_REPLY = re.compile(
    r"\b(?:you(?:'re|\s+are)\s+(?:currently\s+|now\s+)?(?:in|at|near)|your\s+(?:location|position)|location|gps|neighbou?rhood|weather|forecast|"
    r"temperature|degrees|rain(?:ing|y)?|sunny|cloudy|humid|time\s+(?:is|now))\b|°\s*[CF]|\b\d{1,2}:\d{2}\b", re.IGNORECASE)


def needs_previous_reply(text: str) -> bool:
    """True when the message is a short, topic-less dispute, so the previous assistant reply decides what to re-check."""
    t = (text or "").strip()
    return bool(enabled() and t and len(t) <= BARE_DISPUTE_MAX_CHARS and _BARE_DISPUTE.search(t) and not _LOCATION.search(t))


def dispute_tool(text: str, previous_reply: str = "") -> str:
    """Name of the single READ-ONLY tool to force for this turn, or "" for none. A dispute about where the user is, the weather or the
    time forces get_world_state. A short dispute with no topic of its own takes its topic from the previous assistant reply.
    Any other topic forces nothing (forcing an arbitrary tool could trigger a write)."""
    if not enabled():
        return ""
    # "Check the internet and find the location of X" is a request to search, about another place: never a dispute about where the user is
    # (it forced get_world_state on 2026-12-14 and the reply then refused to search).
    from backend.tools.registry import SEARCH_INTENT
    if SEARCH_INTENT.search(text or "") or re.search(r"\blocation\s+of\b", text or "", re.I):
        return ""
    if is_dispute(text) and _LOCATION.search(text or ""):
        return "get_world_state"
    if previous_reply and needs_previous_reply(text) and _PLACE_REPLY.search(previous_reply):
        return "get_world_state"
    return ""


# --- the hold --------------------------------------------------------------------------------------------------------
class ClaimGate:
    """feed() returns the text to send NOW. A reply is held only until its first sentence (or HOLD_CHARS) while no tool has been called.

    state: hold -> pass (clean first sentence, or a tool was called) | suppress (the first sentence claims an action with no tool call).
    In 'suppress' everything is collected in .text and nothing is sent; the caller then retries with a forced tool or rewrites.
    """

    def __init__(self, hold_chars: int = HOLD_CHARS):
        self.hold_chars = hold_chars
        self.state = "hold" if enabled() else "pass"      # JARVIS_FAITHFULNESS=0: nothing is held, nothing is forced (the old behaviour)
        self.text = ""

    @property
    def flagged(self) -> bool:
        return self.state == "suppress"

    def feed(self, chunk: str, tools_called: bool) -> str:
        if self.state == "pass":
            return chunk
        self.text += chunk
        if self.state == "suppress":
            return ""
        if tools_called:
            self.state = "pass"
            return self._flush()
        if _SENTENCE_END.search(self.text) or len(self.text) >= self.hold_chars:
            return self._decide()
        return ""

    def finish(self, tools_called: bool) -> str:
        """End of stream: whatever is still held is decided now."""
        if self.state != "hold" or not self.text:
            return ""
        return self._flush() if tools_called else self._decide()

    def _decide(self) -> str:
        if has_claim(self.text):
            self.state = "suppress"
            return ""
        self.state = "pass"
        return self._flush()

    def _flush(self) -> str:
        out, self.text = self.text, ""
        return out


async def drop_last_turn(graph, config) -> bool:
    """Remove the newest user message and everything after it from the checkpointed thread, so a retry of the same message does not
    leave a duplicate user turn or the false claim in the history the model reads next. False if anything about it is unexpected."""
    from langchain_core.messages import RemoveMessage
    try:
        messages = (await graph.aget_state(config)).values.get("messages") or []
        start = max((i for i, m in enumerate(messages) if getattr(m, "type", "") == "human"), default=None)
        if start is None or any(not getattr(m, "id", None) for m in messages[start:]):
            return False
        await graph.aupdate_state(config, {"messages": [RemoveMessage(id=m.id) for m in messages[start:]]})
        return True
    except Exception:
        return False


async def replace_last_ai(graph, config, text: str) -> None:
    """Overwrite the newest assistant message in the checkpointed thread (same id, so the reducer replaces it)."""
    from langchain_core.messages import AIMessage
    try:
        messages = (await graph.aget_state(config)).values.get("messages") or []
        last = messages[-1] if messages else None
        if last is not None and getattr(last, "type", "") == "ai" and getattr(last, "id", None):
            await graph.aupdate_state(config, {"messages": [AIMessage(id=last.id, content=text)]}, as_node="agent")
    except Exception:
        pass


def honest_rewrite(text: str) -> str:
    """No tool could be forced: drop the sentences that claim an action and say plainly that nothing was checked."""
    claimed = set(claim_sentences(text))
    kept = [s for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s and s not in claimed]
    return "I didn't run a check just now, so this is from my notes and what I was given, not confirmed live. " + " ".join(kept)
