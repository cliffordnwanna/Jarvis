"""Read-only access to the owner's LivePortfolio. There is NO write tool: edits are a later, separately gated step."""
import asyncio
from datetime import datetime, timezone
from typing import Annotated, Optional

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from backend.portfolio import enabled, retrieve, store

STALE_HOURS = 24
SECTIONS = {"profile", "experience", "project", "skills", "education", "certification", "award", "testimonial"}


def _stale(state: dict) -> bool:
    at = state.get("last_synced_at")
    if not at:
        return True
    return (datetime.now(timezone.utc) - datetime.fromisoformat(str(at).replace("Z", "+00:00"))).total_seconds() > STALE_HOURS * 3600


@tool
async def portfolio_read(
    user_id: Annotated[str, InjectedState("user_id")],
    query: str = "",
    sections: Optional[list[str]] = None,
) -> str:
    """
    Read the owner's own published portfolio (LivePortfolio): profile, experience, projects, skills, education, certifications, awards.

    CALL THIS for questions about their career, CV, resume, projects, skills, employers, education or what is on their portfolio, and when
    drafting a CV or cover letter. Pass `query` for a topic or `sections` (profile, experience, project, skills, education, certification,
    award, testimonial). Returns quoted evidence with the portfolio version: cite it as "LivePortfolio (vN)". If something is not in the
    result it is not on the portfolio: say so, then check memory before saying it isn't recorded; do not infer it.
    """
    if not enabled():
        return "LivePortfolio is not enabled."
    state = await asyncio.to_thread(store.get_state, user_id)
    if _stale(state):
        from backend.portfolio.sync import sync
        try:
            await asyncio.wait_for(sync(user_id), timeout=8)
        except Exception:
            pass
    wanted = [s for s in (sections or []) if s in SECTIONS] or None
    rows = await retrieve.search(user_id, query or "portfolio overview", k=8 if wanted or not query else 5, sections=wanted)
    if not rows:
        err = (await asyncio.to_thread(store.get_state, user_id)).get("last_error")
        return "LivePortfolio has no synced content yet" + (f" (last error: {err})" if err else " or is not connected") + ". Do not guess its contents."
    return retrieve.format_block(rows)
