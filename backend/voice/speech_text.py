"""Turn a chat reply into plain text that is pleasant to hear (used before /speak).

Chat replies carry formatting the screen renders but a voice would read aloud: asterisks, hashes, link URLs, code fences, and the
app's own sentinels (__TIMER__, __MAP_PLACES__, __MAP_ROUTE__). Everything is removed or reduced to its words. Pure function.
"""
import re

_FENCE = re.compile(r"```.*?```", re.S)
_SENTINELS = (
    re.compile(r"\s*__TIMER__:\d+(?:\.\d+)?:[^\n]+"),
    re.compile(r"\s*__MAP_PLACES__:\[[\s\S]+?\](?:\n|$)"),
    re.compile(r"\s*__MAP_ROUTE__:\{[\s\S]+?\}(?:\n|$)"),
)
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.M)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+", re.M)
_QUOTE = re.compile(r"^\s*>\s?", re.M)
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", re.M)
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|~~|`)")
_TABLE_SEP = re.compile(r"^\s*\|?[\s:-]*\|[\s|:-]*$", re.M)


def strip_for_speech(text: str) -> str:
    text = text or ""
    for pattern in _SENTINELS:
        text = pattern.sub("", text)
    text = _FENCE.sub(" ", text)
    text = _IMAGE.sub(r"\1", text)
    text = _LINK.sub(r"\1", text)
    text = _URL.sub("", text)
    text = _TABLE_SEP.sub("", text)
    text = text.replace("|", " ")
    text = _HEADING.sub("", text)
    text = _RULE.sub("", text)
    text = _QUOTE.sub("", text)
    text = _BULLET.sub("", text)
    text = _EMPHASIS.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text)
    return text.strip()
