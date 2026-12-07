"""OAuth 2.1 + PKCE client for the LivePortfolio MCP server, so the backend can read the portfolio as the owner without a browser.

Endpoints are discovered, not hard-coded: the MCP server's protected-resource metadata names its authorization server (a Supabase Auth
issuer), whose metadata lists the authorize / token / registration endpoints. JARVIS registers itself once as a PUBLIC client (PKCE, no client
secret), sends the owner through one consent page, and keeps only the refresh token, encrypted (backend/portfolio/crypto.py).

UNVERIFIED until the first real consent: the exact scope the server expects and whether the issuer returns a refresh token for this client.
"""
import asyncio
import base64
import hashlib
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

import httpx

from backend.portfolio import api_base, crypto, mcp_url, store
from backend.portfolio.mcp_client import PortfolioError

PENDING_MINUTES = 10
_access: dict[str, tuple[str, float]] = {}     # user_id -> (access token, expiry epoch); in memory only, never stored


class NotConnected(PortfolioError):
    pass


def redirect_uri() -> str:
    return f"{api_base()}/portfolio/callback"


def scope() -> str:
    return os.getenv("PORTFOLIO_OAUTH_SCOPE", "openid offline_access")


async def _get_json(http: httpx.AsyncClient, url: str) -> dict | None:
    try:
        r = await http.get(url, timeout=10)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def discover(http: httpx.AsyncClient) -> dict:
    origin = urlparse(mcp_url())
    resource = await _get_json(http, f"{origin.scheme}://{origin.netloc}/.well-known/oauth-protected-resource")
    issuers = (resource or {}).get("authorization_servers") or []
    if not issuers:
        raise PortfolioError("LivePortfolio did not publish an authorization server")
    issuer = issuers[0].rstrip("/")
    meta = await _get_json(http, f"{issuer}/.well-known/oauth-authorization-server") or await _get_json(http, f"{issuer}/.well-known/openid-configuration")
    if not meta or not meta.get("authorization_endpoint") or not meta.get("token_endpoint"):
        raise PortfolioError("could not read the authorization server's metadata")
    return meta


async def _ensure_client(user_id: str, meta: dict, http: httpx.AsyncClient, db) -> dict:
    row = await asyncio.to_thread(store.get_oauth, user_id, db)
    if row.get("client_id"):
        return row
    if not meta.get("registration_endpoint"):
        raise PortfolioError("the authorization server does not allow dynamic client registration")
    r = await http.post(meta["registration_endpoint"], timeout=15, json={
        "client_name": "JARVIS", "redirect_uris": [redirect_uri()], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none"})
    if r.status_code >= 300 or not r.json().get("client_id"):
        raise PortfolioError(f"client registration was refused ({r.status_code})")
    data = r.json()
    await asyncio.to_thread(store.save_oauth, user_id, db, client_id=data["client_id"],
                            client_secret_enc=crypto.encrypt(data["client_secret"]) if data.get("client_secret") else None)
    return await asyncio.to_thread(store.get_oauth, user_id, db)


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


async def start(user_id: str, http: httpx.AsyncClient | None = None, db=None) -> str:
    """The URL to send the owner to. Stores a single-use `state` and the encrypted PKCE verifier."""
    crypto._fernet()                                    # fail BEFORE registering anything when the encryption key is missing
    async with _client(http) as h:
        meta = await discover(h)
        row = await _ensure_client(user_id, meta, h, db)
    verifier = secrets.token_urlsafe(64)
    state = secrets.token_urlsafe(32)
    await asyncio.to_thread(store.save_oauth, user_id, db, pending_state=state, pending_verifier_enc=crypto.encrypt(verifier),
                            pending_expires_at=(datetime.now(timezone.utc) + timedelta(minutes=PENDING_MINUTES)).isoformat())
    return meta["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code", "client_id": row["client_id"], "redirect_uri": redirect_uri(), "scope": scope(),
        "code_challenge": _challenge(verifier), "code_challenge_method": "S256", "state": state})


def _client(http):
    class _Ctx:
        async def __aenter__(self_inner):
            self_inner.h = http or httpx.AsyncClient()
            return self_inner.h

        async def __aexit__(self_inner, *exc):
            if http is None:
                await self_inner.h.aclose()
    return _Ctx()


def _token_form(row: dict, **fields) -> dict:
    form = {"client_id": row["client_id"], **fields}
    if row.get("client_secret_enc") and (secret := crypto.decrypt(row["client_secret_enc"])):
        form["client_secret"] = secret
    return form


async def finish(state: str, code: str, http: httpx.AsyncClient | None = None, db=None) -> str:
    """Browser came back with ?code&state. Returns the user id the state belonged to. Single use: the state is cleared either way."""
    row = await asyncio.to_thread(store.find_pending, state, db) if state else None
    if not row:
        raise PortfolioError("unknown or already used authorisation")
    user_id = row["user_id"]
    await asyncio.to_thread(store.save_oauth, user_id, db, pending_state=None, pending_verifier_enc=None, pending_expires_at=None)
    expires = datetime.fromisoformat(str(row["pending_expires_at"]).replace("Z", "+00:00")) if row.get("pending_expires_at") else None
    if not expires or expires < datetime.now(timezone.utc):
        raise PortfolioError("the authorisation expired; start again")
    verifier = crypto.decrypt(row.get("pending_verifier_enc") or "")
    if not verifier:
        raise PortfolioError("the authorisation could not be read; start again")
    async with _client(http) as h:
        meta = await discover(h)
        r = await h.post(meta["token_endpoint"], timeout=15, data=_token_form(
            row, grant_type="authorization_code", code=code, redirect_uri=redirect_uri(), code_verifier=verifier))
    if r.status_code >= 300:
        raise PortfolioError(f"the token request was refused ({r.status_code})")
    data = r.json()
    if not data.get("refresh_token"):
        raise PortfolioError("the server did not return a refresh token")
    await asyncio.to_thread(store.save_oauth, user_id, db, refresh_token_enc=crypto.encrypt(data["refresh_token"]),
                            connected_at=datetime.now(timezone.utc).isoformat())
    if data.get("access_token"):
        _access[user_id] = (data["access_token"], time.time() + float(data.get("expires_in", 300)) - 30)
    return user_id


async def access_token(user_id: str, http: httpx.AsyncClient | None = None, db=None) -> str:
    cached = _access.get(user_id)
    if cached and cached[1] > time.time():
        return cached[0]
    row = await asyncio.to_thread(store.get_oauth, user_id, db)
    refresh = crypto.decrypt(row["refresh_token_enc"]) if row.get("refresh_token_enc") else None
    if not refresh:
        if row.get("refresh_token_enc"):               # stored but unreadable (the server's key changed): not the same as never connected
            raise NotConnected("LivePortfolio: Reconnect needed in Settings (the stored connection can no longer be read)")
        raise NotConnected("LivePortfolio is not connected")
    async with _client(http) as h:
        meta = await discover(h)
        r = await h.post(meta["token_endpoint"], timeout=15, data=_token_form(row, grant_type="refresh_token", refresh_token=refresh))
    if r.status_code in (400, 401):                     # revoked or expired: the owner must reconnect
        await asyncio.to_thread(store.clear_connection, user_id, db)
        _access.pop(user_id, None)
        raise NotConnected("the LivePortfolio connection was revoked or expired; reconnect")
    if r.status_code >= 300:
        raise PortfolioError(f"the token refresh failed ({r.status_code})")
    data = r.json()
    if data.get("refresh_token") and data["refresh_token"] != refresh:     # rotated: the old one is dead, keep the new one
        await asyncio.to_thread(store.save_oauth, user_id, db, refresh_token_enc=crypto.encrypt(data["refresh_token"]))
    _access[user_id] = (data["access_token"], time.time() + float(data.get("expires_in", 300)) - 30)
    return data["access_token"]
