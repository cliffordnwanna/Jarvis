"""package_version: the latest version of a software package straight from its registry (PyPI / npm) and canonical GitHub repo, no web search
(backend/research/versions.py). Read-only; shared by chat, Telegram and voice."""
from langchain_core.tools import tool

from backend.research import versions


@tool
async def package_version(package: str, ecosystem: str = "") -> str:
    """
    Latest released version of a software package or library, from PyPI / npm and its official GitHub releases (not a web search).

    CALL THIS for "what's the latest version of X", "latest LangGraph release", "current FastAPI version". ecosystem: "pypi", "npm" or "" (auto).
    Not for apps, operating systems or languages (Python, iOS, Chrome): use web_search for those.
    """
    name = (package or "").strip().lower()
    if not name:
        return "Say which package."
    eco = (ecosystem or "").strip().lower()
    eco = {"python": "pypi", "pip": "pypi", "node": "npm", "javascript": "npm"}.get(eco, eco if eco in ("pypi", "npm") else "")
    try:
        lk = await versions.lookup(name, eco)
    except Exception:
        lk = None
    if not lk:
        return f"No package named '{package}' was found on {'npm' if eco == 'npm' else 'PyPI' if eco == 'pypi' else 'PyPI or npm'}. Say so; do not guess a version."
    return versions.answer_text(lk) + "\n\nGive the version exactly as above and cite these sources."
