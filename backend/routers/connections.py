"""/connections: Settings status, connect, disconnect, and the public OAuth redirects (/connections/google/callback and, with NOTION_MCP=1,
/connections/notion/callback), each bound by a single-use state."""
import asyncio
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse

from backend.auth import get_current_user
from backend import notion
from backend.connections import crypto, google, store
from backend.notion import oauth as notion_oauth
from backend.portfolio import frontend_url

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("")
async def status(user_id: str = Depends(get_current_user)):
    rows = {r["provider"]: r for r in await asyncio.to_thread(store.list_for_user, user_id)}

    def state(row: dict) -> str:
        if row.get("status") == "needs_reconnect":
            return "needs_reconnect"
        if not row.get("refresh_token_enc"):
            return "not_connected"
        try:
            if crypto.decrypt(row["provider"], row["refresh_token_enc"]) is None:
                return "needs_reconnect"          # stored, but the server's key cannot read it
        except crypto.KeyMissing:
            pass                                  # a server without the key says so when connecting; do not mislabel the row
        return "connected"

    def upgrade(p: str, row: dict) -> str | None:
        # A connected service whose grant lacks a scope this server now asks for (Drive v2's drive.file): one reconnect adds it.
        if state(row) == "connected" and google.missing_scopes(p, row):
            return "Reconnect to allow creating files" if p == "google_drive" else "Reconnect to allow new features"
        return None

    out = {"google": {"configured": google.configured()},
           "services": [{"provider": p, "label": s["label"], "can": google.can_text(p), "status": state(rows.get(p) or {}),
                         "account_email": (rows.get(p) or {}).get("account_email"), "connected_at": (rows.get(p) or {}).get("connected_at"),
                         "last_error": (rows.get(p) or {}).get("last_error"), "upgrade": upgrade(p, rows.get(p) or {})}
                        for p, s in google.SERVICES.items()]}
    if notion.enabled():                          # absent when the flag is off: Settings shows no Notion row at all
        out["notion"] = await notion_oauth.status(user_id)
    return out


@router.post("/{provider}/connect")
async def connect(provider: str, user_id: str = Depends(get_current_user)):
    if provider == notion.PROVIDER and notion.enabled():
        try:
            return {"url": await notion_oauth.start(user_id)}
        except crypto.KeyMissing as exc:
            raise HTTPException(503, str(exc)) from None
        except notion.NotionError as exc:
            raise HTTPException(502, str(exc)) from None
    if provider not in google.SERVICES:
        raise HTTPException(404, "Unknown service")
    try:
        return {"url": await google.start(user_id, provider)}
    except crypto.KeyMissing as exc:
        raise HTTPException(503, str(exc)) from None
    except google.ConnectionProblem as exc:
        raise HTTPException(502, str(exc)) from None


@router.get("/google/callback")
async def callback(code: str = "", state: str = "", error: str = ""):
    target = f"{frontend_url()}/settings"
    if error or not code:
        return RedirectResponse(f"{target}?{urlencode({'connection': 'declined'})}", status_code=303)
    try:
        _, provider = await google.finish(state, code)
    except google.ConnectionProblem as exc:
        logger.error("[connections] callback failed: %s", exc)
        return RedirectResponse(f"{target}?{urlencode({'connection': 'error', 'reason': str(exc)[:120]})}", status_code=303)
    except Exception as exc:
        logger.error("[connections] callback failed (%s)", type(exc).__name__)
        return RedirectResponse(f"{target}?{urlencode({'connection': 'error'})}", status_code=303)
    return RedirectResponse(f"{target}?{urlencode({'connection': 'connected', 'service': provider})}", status_code=303)


@router.get("/notion/callback")
async def notion_callback(code: str = "", state: str = "", error: str = ""):
    target = f"{frontend_url()}/settings/connections/notion"
    if not notion.enabled():
        raise HTTPException(404, "Not found")
    if error or not code:
        return RedirectResponse(f"{target}?{urlencode({'connection': 'declined'})}", status_code=303)
    try:
        await notion_oauth.finish(state, code)
    except notion.NotionError as exc:
        logger.error("[connections] notion callback failed: %s", exc)
        return RedirectResponse(f"{target}?{urlencode({'connection': 'error', 'reason': str(exc)[:120]})}", status_code=303)
    except Exception as exc:
        logger.error("[connections] notion callback failed (%s)", type(exc).__name__)
        return RedirectResponse(f"{target}?{urlencode({'connection': 'error'})}", status_code=303)
    return RedirectResponse(f"{target}?{urlencode({'connection': 'connected', 'service': 'notion'})}", status_code=303)


@router.delete("/{provider}")
async def disconnect(provider: str, user_id: str = Depends(get_current_user)):
    if provider == notion.PROVIDER and notion.enabled():
        await notion_oauth.disconnect(user_id)
        return {"connected": False}
    if provider not in google.SERVICES:
        raise HTTPException(404, "Unknown service")
    await google.disconnect(user_id, provider)
    return {"connected": False}
