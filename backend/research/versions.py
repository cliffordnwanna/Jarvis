"""Latest version of a software package, from the registries themselves: no web search, no aggregator, no model writing the number.

"Research the latest LangGraph release" cited Releasebot, Patchwire and an unrelated fork (2026-12-14). For "latest version/release of <package>":
  * PyPI JSON API   https://pypi.org/pypi/<name>/json      -> version, upload date, project URLs (finds the canonical GitHub repo)
  * npm registry    https://registry.npmjs.org/<name>/latest -> version, repository
  * GitHub          https://api.github.com/repos/<org>/<repo>/releases/latest (tags if there are no releases) of the CANONICAL repo only
The answer is built by code from those fields and cites them. Used by the research graph (before any web search) and by the chat tool
package_version. Network errors give no source, never an exception.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import httpx

TIMEOUT = httpx.Timeout(8.0, connect=4.0)
HEADERS = {"User-Agent": "JarvisResearch/1.0 (+personal assistant; read-only)", "Accept": "application/json"}

# Canonical homes for packages the owner asks about. Anything else: the registry's own project URLs name the repo.
KNOWN = {
    "langgraph": {"pypi": "langgraph", "github": "langchain-ai/langgraph", "display": "LangGraph"},
    "langchain": {"pypi": "langchain", "github": "langchain-ai/langchain", "display": "LangChain"},
    "langsmith": {"pypi": "langsmith", "github": "langchain-ai/langsmith-sdk", "display": "LangSmith"},
    "fastapi": {"pypi": "fastapi", "github": "fastapi/fastapi", "display": "FastAPI"},
    "openai": {"pypi": "openai", "github": "openai/openai-python", "display": "openai (Python)"},
    "anthropic": {"pypi": "anthropic", "github": "anthropics/anthropic-sdk-python", "display": "anthropic (Python)"},
    "pydantic": {"pypi": "pydantic", "github": "pydantic/pydantic", "display": "Pydantic"},
    "mem0": {"pypi": "mem0ai", "github": "mem0ai/mem0", "display": "Mem0"},
    "mem0ai": {"pypi": "mem0ai", "github": "mem0ai/mem0", "display": "Mem0"},
    "letta": {"pypi": "letta", "github": "letta-ai/letta", "display": "Letta"},
    "crewai": {"pypi": "crewai", "github": "crewAIInc/crewAI", "display": "CrewAI"},
    "autogen": {"pypi": "autogen-agentchat", "github": "microsoft/autogen", "display": "AutoGen"},
    "livekit-agents": {"pypi": "livekit-agents", "github": "livekit/agents", "display": "LiveKit Agents"},
    "react": {"npm": "react", "github": "facebook/react", "display": "React"},
    "next": {"npm": "next", "github": "vercel/next.js", "display": "Next.js"},
    "next.js": {"npm": "next", "github": "vercel/next.js", "display": "Next.js"},
    "nextjs": {"npm": "next", "github": "vercel/next.js", "display": "Next.js"},
    "typescript": {"npm": "typescript", "github": "microsoft/TypeScript", "display": "TypeScript"},
}
# Not packages: these "latest version" questions are left to the normal research path (official sites rank first there).
NOT_PACKAGES = {"python", "node", "nodejs", "ios", "android", "windows", "macos", "linux", "chrome", "firefox", "ubuntu", "java", "go", "golang",
                "rust", "iphone", "kernel", "it", "this", "that", "the", "a", "an", "app", "software", "version", "release", "model", "gpt"}

_NAME = r"[A-Za-z][\w.@/-]*"
_PATTERNS = [
    re.compile(rf"\b(?:latest|newest|current|most\s+recent)\s+(?:stable\s+)?(?:version|release)s?\s+of\s+(?:the\s+)?(?P<n>{_NAME})(?:\s+(?P<eco>npm|python|pypi|node)\b)?", re.I),
    re.compile(rf"\b(?:latest|newest|current|most\s+recent)\s+(?P<n>{_NAME})\s+(?:(?P<eco>npm|python|pypi)\s+)?(?:package\s+)?(?:version|release)s?\b", re.I),
    re.compile(rf"\b(?P<n>{_NAME})(?:\s+(?P<eco>npm|python|pypi))?(?:\s+package)?\s*(?:'s\s+)?(?:latest|newest|current)\s+(?:version|release)\b", re.I),
]


def package_of(goal: str) -> tuple[str, str] | None:
    """(package word as asked, ecosystem hint 'npm'|'pypi'|'') for a latest-version question about a package, else None."""
    text = (goal or "").strip()
    for rx in _PATTERNS:
        m = rx.search(text)
        if not m:
            continue
        name = m.group("n").strip(" ?.!,'\"").lower()
        eco = (m.group("eco") or "").lower()
        if re.search(r"\bnpm\b", text, re.I):
            eco = "npm"
        elif re.search(r"\b(?:python|pypi|pip)\b", text, re.I) and name != "python":
            eco = eco or "pypi"
        eco = {"python": "pypi", "node": "npm"}.get(eco, eco)
        if name and name not in NOT_PACKAGES:
            return name, eco
    return None


@dataclass
class Source:
    title: str
    url: str
    claim: str
    quote: str


@dataclass
class Lookup:
    name: str
    display: str
    version: str = ""
    released: str = ""
    registry: str = ""
    github_repo: str = ""
    github_tag: str = ""
    github_date: str = ""
    sources: list[Source] = field(default_factory=list)


def _github_repo(urls) -> str:
    for u in urls or []:
        parts = urlsplit(str(u)).path.strip("/").split("/")
        if "github.com" in str(u) and len(parts) >= 2 and parts[0] and parts[1]:
            return f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return ""


async def _get(http: httpx.AsyncClient, url: str) -> dict | None:
    try:
        r = await http.get(url, timeout=TIMEOUT, headers=HEADERS)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def lookup(name: str, eco: str = "", http: httpx.AsyncClient | None = None) -> Lookup | None:
    """Registry facts for the package, or None when no registry knows it."""
    known = KNOWN.get(name.lower(), {})
    pypi_name = known.get("pypi") or (name if eco in ("", "pypi") else "")
    npm_name = known.get("npm") or (name if eco in ("", "npm") and not known.get("pypi") else "")
    if eco == "npm":
        pypi_name = ""
    if eco == "pypi":
        npm_name = ""
    own = http is None
    http = http or httpx.AsyncClient(follow_redirects=True)
    try:
        out = Lookup(name=name, display=known.get("display") or name)
        repo = known.get("github", "")
        if pypi_name:
            d = await _get(http, f"https://pypi.org/pypi/{pypi_name}/json")
            if d and d.get("info", {}).get("version"):
                v = d["info"]["version"]
                files = (d.get("releases") or {}).get(v) or []
                when = (files[0].get("upload_time_iso_8601") or files[0].get("upload_time") or "")[:10] if files else ""
                out.version, out.released, out.registry = v, when, "PyPI"
                url = f"https://pypi.org/project/{pypi_name}/{v}/"
                out.sources.append(Source(f"PyPI: {pypi_name} {v}", url, f"PyPI lists {pypi_name} {v} as the latest version" + (f", uploaded {when}" if when else ""),
                                          f"{pypi_name} {v}" + (f" uploaded {when}" if when else "")))
                repo = repo or _github_repo((d["info"].get("project_urls") or {}).values()) or _github_repo([d["info"].get("home_page")])
        if not out.version and npm_name:
            d = await _get(http, f"https://registry.npmjs.org/{npm_name}/latest")
            if d and d.get("version"):
                v = d["version"]
                out.version, out.registry = v, "npm"
                url = f"https://www.npmjs.com/package/{npm_name}/v/{v}"
                out.sources.append(Source(f"npm: {npm_name} {v}", url, f"npm lists {npm_name} {v} as the latest version (dist-tag latest)", f"{npm_name} {v} latest"))
                rep = d.get("repository")
                repo = repo or _github_repo([rep.get("url") if isinstance(rep, dict) else rep])
        if not out.version:
            return None
        if repo:
            out.github_repo = repo
            rel = await _get(http, f"https://api.github.com/repos/{repo}/releases/latest")
            if rel and rel.get("tag_name"):
                out.github_tag, out.github_date = rel["tag_name"], (rel.get("published_at") or "")[:10]
                out.sources.append(Source(f"GitHub releases: {repo}", rel.get("html_url") or f"https://github.com/{repo}/releases",
                                          f"The latest GitHub release of {repo} is {out.github_tag}" + (f", published {out.github_date}" if out.github_date else ""),
                                          f"{out.github_tag} {out.github_date}".strip()))
            else:
                tags = await _get(http, f"https://api.github.com/repos/{repo}/tags?per_page=1")
                if isinstance(tags, list) and tags and tags[0].get("name"):
                    out.github_tag = tags[0]["name"]
                    out.sources.append(Source(f"GitHub tags: {repo}", f"https://github.com/{repo}/tags", f"The newest tag in {repo} is {out.github_tag}", out.github_tag))
        return out
    finally:
        if own:
            await http.aclose()


def answer_text(lk: Lookup) -> str:
    """The answer, written by code from the registry fields, with [n] citations and a Sources list."""
    first = f"The latest {lk.display} version is **{lk.version}** on {lk.registry}" + (f", released {lk.released}" if lk.released else "") + " [1]."
    parts = [first]
    if lk.github_tag:
        n = 2
        same = lk.version in lk.github_tag
        parts.append(f"The canonical repository, {lk.github_repo}, shows {lk.github_tag}" + (f" ({lk.github_date})" if lk.github_date else "")
                     + (" as its latest release" if same else " as its latest GitHub release or tag (repositories that hold several packages tag each one)") + f" [{n}].")
    sources = "\n".join(f"{i}. [{s.title}]({s.url})" for i, s in enumerate(lk.sources, 1))
    return " ".join(parts) + "\n\nSources:\n" + sources


async def latest_answer(goal: str, http: httpx.AsyncClient | None = None) -> tuple[str, Lookup] | None:
    found = package_of(goal)
    if not found:
        return None
    lk = await lookup(*found, http=http)
    return (answer_text(lk), lk) if lk else None
