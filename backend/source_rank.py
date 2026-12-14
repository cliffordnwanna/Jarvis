"""Source quality for "what is the latest / current version / release" questions. Pure functions: no network, no framework imports.

A search engine mixes the official page with blogs, mirrors and old documentation. For a question whose answer changes over time:
  * official primary domains (python.org for Python, go.dev for Go, ...) are listed first;
  * every result shows its host and a date (the one the search API gave, else one found in the text, else "date unknown");
  * within the same kind of source, the newest dated result comes first;
  * the model is told that where sources disagree the newest dated one wins, and to say its date.
"""
from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlsplit

# Preferred for every question (unchanged from before this module existed: the research eval is sensitive to it).
PRIMARY_HOSTS = (
    "wikipedia.org", "britannica.com", "sec.gov", "github.com", "docs.python.org", "python.org", "go.dev", "kernel.org", "nasa.gov", "who.int",
)
# Official sites of products that have versions: preferred ONLY for latest/current-version questions.
PRODUCT_HOSTS = (
    "nodejs.org", "nextjs.org", "react.dev", "postgresql.org", "rust-lang.org", "djangoproject.com", "fastapi.tiangolo.com", "openai.com",
    "anthropic.com", "ubuntu.com", "debian.org", "mozilla.org", "typescriptlang.org", "npmjs.com", "pypi.org",
    # vendor docs and blogs of the agent frameworks the owner asks about
    "langchain.com", "langchain.dev", "langchain-ai.github.io", "mem0.ai", "letta.com", "getzep.com", "crewai.com", "microsoft.github.io", "livekit.io",
)
# Release aggregators and changelog mirrors: below everything, for every question (2026-12-14: Releasebot and Patchwire were cited for LangGraph).
AGGREGATOR_HOSTS = (
    "releasebot", "patchwire", "newreleases.io", "libraries.io", "piwheels.org", "pypistats.org", "snyk.io", "socket.dev", "deps.dev", "openbase.com",
    "pkgstats", "versio.io", "releasealert", "changelogs.md", "releases.io", "allreleases", "githubhelp", "awesomeopensource.com", "opensourcelibs",
)
# Canonical GitHub organisations: a repository under any other owner is a fork or a third party, never the primary source.
CANONICAL_ORGS = {
    "langgraph": ("langchain-ai",), "langchain": ("langchain-ai",), "langsmith": ("langchain-ai",), "fastapi": ("fastapi", "tiangolo"),
    "openai": ("openai",), "anthropic": ("anthropics",), "mem0": ("mem0ai",), "letta": ("letta-ai", "cpacker"), "zep": ("getzep",),
    "graphiti": ("getzep",), "crewai": ("crewaiinc", "joaomdmoura"), "autogen": ("microsoft",), "react": ("facebook",), "next.js": ("vercel",),
    "nextjs": ("vercel",), "typescript": ("microsoft",), "pydantic": ("pydantic",), "livekit": ("livekit",), "langmem": ("langchain-ai",),
}

# Product word in the question -> its official domain, for one extra, domain-restricted search.
OFFICIAL_DOMAIN = {
    "python": "python.org", "node": "nodejs.org", "nodejs": "nodejs.org", "next.js": "nextjs.org", "nextjs": "nextjs.org", "react": "react.dev",
    "postgres": "postgresql.org", "postgresql": "postgresql.org", "golang": "go.dev", "rust": "rust-lang.org", "django": "djangoproject.com",
    "fastapi": "fastapi.tiangolo.com", "typescript": "typescriptlang.org", "ubuntu": "ubuntu.com", "debian": "debian.org", "firefox": "mozilla.org",
    "linux kernel": "kernel.org", "openai": "openai.com", "anthropic": "anthropic.com",
}

_LATEST = re.compile(r"\b(?:latest|newest|current(?:ly)?|most\s+recent|up[- ]to[- ]date|stable)\b.{0,40}\b(?:version|release|build|lts)\b"
                     r"|\b(?:version|release)\b.{0,30}\b(?:latest|newest|current|now|today)\b|\blatest\s+(?:python|node|go|rust|java|ios|android|release|version)\b"
                     r"|\bwhat\s+version\b", re.IGNORECASE)


def is_latest_query(query: str) -> bool:
    return bool(_LATEST.search(query or ""))


def host(url: str) -> str:
    return (urlsplit(url or "").hostname or "").removeprefix("www.")


def canonical_orgs(query: str) -> set[str]:
    """GitHub owners that are canonical for the products the question names (lower case)."""
    q = (query or "").lower()
    return {org for word, orgs in CANONICAL_ORGS.items() if re.search(rf"(?<![\w.]){re.escape(word)}(?![\w])", q) for org in orgs}


def is_aggregator(url: str) -> bool:
    h = host(url)
    return any(a in h for a in AGGREGATOR_HOSTS)


def authority(url: str, latest: bool = False, query: str = "") -> int:
    """2 = government / education / intergovernmental / known primary host, 1 = .org, else 0, -1 = aggregator or changelog mirror. Orders
    candidates only. `latest`: official product sites count as primary too. `query`: on github.com, a repository whose owner is not the
    canonical organisation for a product the question names is a fork or a third party (0, not 2)."""
    h = host(url)
    if is_aggregator(url):
        return -1
    if h == "github.com" or h.endswith(".github.com"):
        orgs = canonical_orgs(query)
        if orgs:
            owner = (urlsplit(url).path.strip("/").split("/") or [""])[0].lower()
            return 2 if owner in orgs else 0
    labels = h.split(".")
    hosts = PRIMARY_HOSTS + PRODUCT_HOSTS if latest else PRIMARY_HOSTS
    if any(h == p or h.endswith("." + p) for p in hosts) or labels[-1] in ("gov", "edu", "int", "mil") or (len(labels) > 2 and labels[-2] in ("gov", "edu", "ac")):
        return 2
    return 1 if labels[-1] == "org" else 0


def official_domain(query: str) -> str:
    q = (query or "").lower()
    for word, domain in OFFICIAL_DOMAIN.items():
        if re.search(rf"(?<![\w.]){re.escape(word)}(?![\w])", q):
            return domain
    return ""


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_MDY = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d{2})\b")
_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(20\d{2})\b")


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_date(text: str) -> date | None:
    """The newest full date written in the text, or None. Page text can carry several (release notes); the newest is the best 'as of'."""
    found: list[date] = []
    for m in _ISO.finditer(text or ""):
        found.append(_safe(int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _MDY.finditer(text or ""):
        found.append(_safe(int(m.group(3)), _MONTHS[m.group(1).lower()[:3]], int(m.group(2))))
    for m in _DMY.finditer(text or ""):
        found.append(_safe(int(m.group(3)), _MONTHS[m.group(2).lower()[:3]], int(m.group(1))))
    found = [d for d in found if d]
    return max(found) if found else None


def result_date(result: dict) -> tuple[date | None, str]:
    """(date, where it came from): 'published' = the search API's own field, 'in text' = found in the title or snippet, '' = unknown."""
    raw = str(result.get("published_date") or result.get("date") or "")
    d = find_date(raw)
    if not d and raw:
        try:
            d = date.fromisoformat(raw[:10])
        except ValueError:
            d = None
    if d:
        return d, "published"
    d = find_date(f"{result.get('title', '')} {result.get('content', '')}")
    return (d, "in text") if d else (None, "")


def rank(results: list[dict], latest: bool) -> list[dict]:
    """Original order, except for a latest/current question: official hosts first, then newest dated first, undated last within a tier."""
    if not latest:
        return list(results)
    def key(item):
        i, r = item
        d, _ = result_date(r)
        return (-authority(r.get("url", ""), True), -(d.toordinal() if d else 0), i)
    return [r for _, r in sorted(enumerate(results), key=key)]


LATEST_HEADER = ("This is a latest/current-version question. Official sources are listed first and every result shows its date. "
                 "Where sources disagree about which is the latest, the NEWEST dated source wins: name it and give its date. "
                 "Do not state a version you only saw in an undated or older result as the latest.")


def format_results(results: list[dict], latest: bool, limit: int = 4, summary: str = "") -> str:
    ranked = rank(results, latest)[:limit]
    lines: list[str] = []
    if latest:
        lines.append(LATEST_HEADER)
    if summary and not latest:
        lines.append(f"Summary: {summary}")     # the engine's own summary is not shown for latest questions: it is where stale versions came from
    for r in ranked:
        url = r.get("url", "")
        d, how = result_date(r)
        when = f"{d.isoformat()} ({how})" if d else "date unknown"
        tag = " [official]" if latest and authority(url, True) == 2 else ""
        lines.append(f"\n• {r.get('title', '')}{tag} — {host(url) or 'unknown host'} — {when}: {str(r.get('content', ''))[:200]}")
        if url:
            lines.append(f"  Source: {url}")
    return "\n".join(lines) if ranked else "No results found."
