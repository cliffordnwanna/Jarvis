"""Notion MCP OAuth: the shared MCP steps (backend/mcp_oauth.py) with storage in the `connections` table (provider "notion").

No migration: the table has no client_id column, so the dynamically registered client id travels inside the encrypted blobs:
  pending_verifier_enc = encrypt({"v": PKCE verifier, "c": client_id})       (10 minutes, single use)
  refresh_token_enc    = encrypt({"r": refresh token, "c": client_id})
Encryption is backend/connections/crypto.py with its own HKDF context ("jarvis-connection-v1:notion"). Access tokens live in memory only.
A refused refresh marks the row needs_reconnect ONCE and stops (no retry loop). Personal workspaces only: after consent, notion-get-self's
user email must pass the same employer-domain check as Google (backend/connections/google.email_allowed), else nothing is stored.
"""
from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

import httpx

from backend import mcp_oauth
from backend.connections import crypto, store
from backend.notion import LABEL, PROVIDER, NotConnected, NotionError, mcp_url

logger = logging.getLogger(__name__)
PENDING_MINUTES = 10
SCOPE = "default"
_access: dict[str, tuple[str, float]] = {}        # user_id -> (access token, expiry epoch); memory only
_meta: dict | None = None                          # the authorization server's metadata, per process


def redirect_uri() -> str:
    from backend.portfolio import api_base
    return f"{api_base()}/connections/notion/callback"


def _seal(data: dict) -> str:
    return crypto.encrypt(PROVIDER, json.dumps(data))


def _open(token: str | None) -> dict | None:
    if not token:
        return None
    raw = crypto.decrypt(PROVIDER, token)
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return None


async def _metadata(http: httpx.AsyncClient) -> dict:
    global _meta
    if _meta is None:
        _meta = await mcp_oauth.discover(http, mcp_url(), LABEL, NotionError)
    return _meta


def _client(http):
    class _Ctx:
        async def __aenter__(self):
            self.h = http or httpx.AsyncClient()
            return self.h

        async def __aexit__(self, *exc):
            if http is None:
                await self.h.aclose()
    return _Ctx()


async def start(user_id: str, http: httpx.AsyncClient | None = None, db=None) -> str:
    """The consent URL. Registers a fresh public client (cheap; the id rides in the encrypted pending blob)."""
    crypto._fernet(PROVIDER)                         # fail BEFORE registering anything when the key is missing
    async with _client(http) as h:
        meta = await _metadata(h)
        client = await mcp_oauth.register(h, meta, redirect_uri(), NotionError)
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    await asyncio.to_thread(store.save, user_id, PROVIDER, db, scopes=SCOPE, pending_state=state,
                            pending_verifier_enc=_seal({"v": verifier, "c": client["client_id"]}),
                            pending_expires_at=(datetime.now(timezone.utc) + timedelta(minutes=PENDING_MINUTES)).isoformat())
    return mcp_oauth.authorize_url(meta, client["client_id"], redirect_uri(), SCOPE, verifier, state)


async def finish(state: str, code: str, http: httpx.AsyncClient | None = None, db=None, who=None) -> str:
    """The browser came back with ?code&state. Returns the user id. The state is single use: cleared whatever happens next.
    `who(access_token) -> dict` is notion-get-self (injectable for tests)."""
    row = await asyncio.to_thread(store.find_pending, state, db) if state else None
    if not row or row.get("provider") != PROVIDER:
        raise NotionError("unknown or already used authorisation")
    user_id = row["user_id"]
    await asyncio.to_thread(store.save, user_id, PROVIDER, db, pending_state=None, pending_verifier_enc=None, pending_expires_at=None)
    expires = datetime.fromisoformat(str(row["pending_expires_at"]).replace("Z", "+00:00")) if row.get("pending_expires_at") else None
    if not expires or expires < datetime.now(timezone.utc):
        raise NotionError("the authorisation expired; start again")
    pending = _open(row.get("pending_verifier_enc"))
    if not pending or not pending.get("v") or not pending.get("c"):
        raise NotionError("the authorisation could not be read; start again")
    async with _client(http) as h:
        meta = await _metadata(h)
        r = await h.post(meta["token_endpoint"], timeout=15, data={"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
                                                                   "client_id": pending["c"], "code_verifier": pending["v"]})
    if r.status_code >= 300:
        raise NotionError(f"Notion refused the sign-in ({r.status_code})")
    data = r.json()
    if not data.get("refresh_token"):
        raise NotionError("Notion did not return a refresh token; connect again")
    from backend.notion import client as notion_client
    me = await (who or notion_client.get_self)(data["access_token"])
    from backend.connections.google import email_allowed
    email = ((me or {}).get("user") or {}).get("email") or ""
    if not email_allowed(email):
        raise NotionError("Personal Notion workspaces only")
    workspace = ((me or {}).get("workspace") or {}).get("name") or "Notion"
    await asyncio.to_thread(store.save, user_id, PROVIDER, db, refresh_token_enc=_seal({"r": data["refresh_token"], "c": pending["c"]}),
                            account_email=workspace[:120], status="connected", connected_at=datetime.now(timezone.utc).isoformat(), last_error=None)
    _access[user_id] = (data["access_token"], time.time() + float(data.get("expires_in", 3600)) - 60)
    return user_id


async def access_token(user_id: str, http: httpx.AsyncClient | None = None, db=None) -> str:
    cached = _access.get(user_id)
    if cached and cached[1] > time.time():
        return cached[0]
    row = await asyncio.to_thread(store.get, user_id, PROVIDER, db)
    if row.get("status") == "needs_reconnect":
        raise NotConnected("Notion needs to be reconnected: open Settings > Connections > Notion")
    try:
        sealed = _open(row.get("refresh_token_enc"))
    except crypto.KeyMissing:
        raise NotionError("Notion cannot be used from here: this server has no connection key. Say so; do not guess") from None
    if not sealed:
        if row.get("refresh_token_enc"):
            raise NotConnected("Notion: Reconnect needed in Settings (the stored connection can no longer be read)")
        raise NotConnected("Notion is not connected: open Settings > Connections and connect it")
    async with _client(http) as h:
        meta = await _metadata(h)
        r = await h.post(meta["token_endpoint"], timeout=15, data={"grant_type": "refresh_token", "refresh_token": sealed["r"], "client_id": sealed["c"]})
    if r.status_code in (400, 401):
        # Revoked or expired: mark it ONCE and stop. The owner reconnects; nothing retries in a loop.
        _access.pop(user_id, None)
        logger.error("[notion] refresh refused (%s): marked needs_reconnect", mcp_oauth.oauth_error(r) or r.status_code)
        await asyncio.to_thread(store.clear_secret, user_id, PROVIDER, db, "needs_reconnect", "revoked or expired")
        raise NotConnected("Notion access was revoked or expired: open Settings > Connections > Notion and reconnect")
    if r.status_code >= 300:
        raise NotionError(f"Notion could not be reached right now ({r.status_code})")
    data = r.json()
    if data.get("refresh_token") and data["refresh_token"] != sealed["r"]:      # rotated: the old one is dead, keep the new one
        await asyncio.to_thread(store.save, user_id, PROVIDER, db, refresh_token_enc=_seal({"r": data["refresh_token"], "c": sealed["c"]}))
    _access[user_id] = (data["access_token"], time.time() + float(data.get("expires_in", 3600)) - 60)
    return data["access_token"]


async def disconnect(user_id: str, db=None) -> None:
    """Notion publishes no revocation endpoint: forget the token here (the owner can also remove JARVIS under Notion's Connections)."""
    _access.pop(user_id, None)
    await asyncio.to_thread(store.clear_secret, user_id, PROVIDER, db, "pending", None)
    await asyncio.to_thread(store.save, user_id, PROVIDER, db, account_email=None, connected_at=None)


async def status(user_id: str, db=None) -> dict:
    row = await asyncio.to_thread(store.get, user_id, PROVIDER, db)
    state = "not_connected"
    if row.get("status") == "needs_reconnect":
        state = "needs_reconnect"
    elif row.get("refresh_token_enc"):
        try:
            state = "connected" if _open(row["refresh_token_enc"]) else "needs_reconnect"
        except crypto.KeyMissing:
            state = "connected"
    return {"provider": PROVIDER, "label": LABEL, "status": state, "workspace": row.get("account_email") if state == "connected" else None,
            "connected_at": row.get("connected_at"), "last_error": row.get("last_error")}
