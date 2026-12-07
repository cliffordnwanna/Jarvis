"""LivePortfolio settings API. Everything is 404 unless JARVIS_PORTFOLIO=1. user_id always comes from the validated JWT; the OAuth callback is the
one unauthenticated route and is bound to a user only by the single-use, 10-minute `state` created for them in /portfolio/connect."""
import asyncio
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import RedirectResponse

from backend.auth import get_current_user
from backend.portfolio import crypto, enabled, frontend_url, oauth, store
from backend.portfolio.mcp_client import PortfolioError

logger = logging.getLogger(__name__)
router = APIRouter()


def _require_enabled():
    if not enabled():
        raise HTTPException(404, "Not found")


@router.get("/status")
async def status(user_id: str = Depends(get_current_user)):
    _require_enabled()
    state = await asyncio.to_thread(store.get_state, user_id)
    row = await asyncio.to_thread(store.get_oauth, user_id)
    chunks = await asyncio.to_thread(store.load_chunks, user_id)
    snap = await asyncio.to_thread(store.latest_snapshot, user_id) if row.get("refresh_token_enc") else None
    name = ((snap or {}).get("content") or {}).get("name")
    suggested = name.strip() if isinstance(name, str) and 0 < len(name.strip()) <= 60 else None      # offered in Settings > Profile, never applied automatically
    stored = bool(row.get("refresh_token_enc"))
    try:
        unreadable = stored and crypto.decrypt(row["refresh_token_enc"]) is None       # stored, but the server's key cannot read it
    except crypto.KeyMissing:
        unreadable = False
    return {"enabled": True, "suggested_name": suggested, "connected": stored and not unreadable, "needs_reconnect": unreadable,
            "last_version": state.get("last_version"),
            "last_synced_at": state.get("last_synced_at"), "last_error": state.get("last_error"), "chunks": len(chunks)}


@router.post("/connect")
async def connect(user_id: str = Depends(get_current_user)):
    _require_enabled()
    try:
        return {"url": await oauth.start(user_id)}
    except crypto.KeyMissing as exc:
        raise HTTPException(503, str(exc)) from None
    except PortfolioError as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/callback")
async def callback(background_tasks: BackgroundTasks, code: str = "", state: str = "", error: str = ""):
    _require_enabled()
    target = f"{frontend_url()}/settings"
    if error or not code:
        return RedirectResponse(f"{target}?{urlencode({'portfolio': 'declined'})}", status_code=303)
    try:
        user_id = await oauth.finish(state, code)
    except Exception as exc:
        logger.error("[portfolio] callback failed (%s)", type(exc).__name__)
        return RedirectResponse(f"{target}?{urlencode({'portfolio': 'error'})}", status_code=303)
    from backend.portfolio.sync import sync
    background_tasks.add_task(sync, user_id, True)
    return RedirectResponse(f"{target}?{urlencode({'portfolio': 'connected'})}", status_code=303)


@router.post("/sync")
async def sync_now(user_id: str = Depends(get_current_user)):
    _require_enabled()
    from backend.portfolio.sync import sync
    return await sync(user_id, force=True)


@router.get("/conflicts")
async def conflicts(user_id: str = Depends(get_current_user)):
    _require_enabled()
    from backend.portfolio.conflicts import find_conflicts
    return {"conflicts": await find_conflicts(user_id)}


@router.delete("/connection")
async def disconnect(user_id: str = Depends(get_current_user)):
    _require_enabled()
    await asyncio.to_thread(store.clear_connection, user_id)
    oauth._access.pop(user_id, None)
    return {"connected": False}
