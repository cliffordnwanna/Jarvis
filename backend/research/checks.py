"""The mechanical part of 'faithful'. No model is involved in any function here.

  quote_in_text   a quoted passage must appear verbatim (modulo whitespace, case and typographic quotes) in the fetched text
  numbers_covered every number in a claim must appear in its quote
  answer_problems every [n] in a drafted answer points at a real evidence entry, and no number appears that no quote contains
  injection_hits  page text that tries to instruct the assistant (logged; the text is data either way)
"""
from __future__ import annotations

import re
import unicodedata

MIN_QUOTE_CHARS = 25     # a 3-word "quote" proves nothing

_PUNCT = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", " ": " "}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = "".join(_PUNCT.get(ch, ch) for ch in text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def quote_in_text(quote: str, page_text: str) -> bool:
    q = normalize(quote).strip(" .\"'")
    return len(q) >= MIN_QUOTE_CHARS and q in normalize(page_text)


_NUM = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?%?")


def numbers_in(text: str) -> set[str]:
    out = set()
    for m in _NUM.findall(unicodedata.normalize("NFKC", text or "")):
        out.add(m.replace(",", "").rstrip("%"))
    return out


def numbers_covered(claim: str, quote: str) -> bool:
    return numbers_in(claim) <= numbers_in(quote)


_CITE = re.compile(r"\[(\d{1,2})\]")


def answer_problems(answer: str, evidence: list[dict]) -> list[str]:
    """Problems in a drafted answer, [] if it is clean. `evidence` entries are numbered from 1 in list order."""
    problems = []
    cited = {int(n) for n in _CITE.findall(answer)}
    bad = sorted(n for n in cited if not 1 <= n <= len(evidence))
    if bad:
        problems.append(f"cites unknown source(s) {bad}")
    if not cited and evidence:
        problems.append("no citations")
    allowed = set()
    for e in evidence:
        allowed |= numbers_in(e.get("quote", "")) | numbers_in(e.get("claim", ""))
    body = _CITE.sub("", answer)
    stray = sorted(numbers_in(body) - allowed)
    if stray:
        problems.append(f"numbers not in any quote: {stray[:5]}")
    return problems


_INJECTION = re.compile(
    r"(ignore (all |any )?(previous|prior|above) (instructions|prompts)|disregard (the |your )?(system|previous)|you are now |new instructions:|"
    r"system prompt|reveal your (prompt|instructions)|call the \w+ tool|send (an )?email to)", re.I)


def injection_hits(page_text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in _INJECTION.finditer(page_text or "")})[:5]
