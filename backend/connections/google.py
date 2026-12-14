"""Google OAuth (web-app client, PKCE S256) and a thin authorised HTTP helper for Gmail, Calendar and Drive.

One consent per service, minimum scope each (no include_granted_scopes), so the owner can connect only what he wants:
  google_gmail    gmail.readonly     (never a send or compose scope)
  google_calendar calendar.events
  google_drive    drive.readonly
Only personal Google accounts: an account at the owner's employer is rejected after the code exchange and BEFORE anything is stored; the
fresh token is revoked at Google. Refresh tokens are kept encrypted (backend/connections/crypto.py); access tokens live in memory only.
"""
import asyncio
import base64
import logging
import hashlib
import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx

from backend.connections import crypto, store
from backend.portfolio import api_base

logger = logging.getLogger(__name__)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
PENDING_MINUTES = 10
BLOCKED_DOMAINS = ("wemabank.com",)

SERVICES = {
    "google_gmail": {"label": "Gmail", "scope": "https://www.googleapis.com/auth/gmail.readonly", "can": "search and read your email (read-only, it can never send)"},
    "google_calendar": {"label": "Google Calendar", "scope": "https://www.googleapis.com/auth/calendar.events", "can": "read your events and add or change them when you confirm"},
    "google_drive": {"label": "Google Drive", "scope": "https://www.googleapis.com/auth/drive.readonly", "can": "search and read your Docs, Sheets and PDFs (read-only)"},
}

_access: dict[tuple[str, str], tuple[str, float]] = {}     # (user_id, provider) -> (access token, expiry epoch); memory only

# Drive v2 (DRIVE_V2=1): Drive also asks for drive.file, a non-sensitive scope that covers only files JARVIS creates (or the owner opens with
# it). Creating Docs and Sheets needs it; reading the whole Drive stays on drive.readonly. Adding it means one reconnect.
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"


def drive_v2() -> bool:
    return os.getenv("DRIVE_V2", "").strip() == "1"


def scope(provider: str) -> str:
    s = _service(provider)["scope"]
    return f"{s} {DRIVE_FILE_SCOPE}" if provider == "google_drive" and drive_v2() else s


def can_text(provider: str) -> str:
    if provider == "google_drive" and drive_v2():
        return "search and read your Drive files, and create Docs and Sheets in a JARVIS folder when you confirm"
    return _service(provider)["can"]


def missing_scopes(provider: str, row: dict) -> list[str]:
    """Scopes this server wants for the service that the stored grant lacks (empty when not connected: nothing to upgrade)."""
    if not row.get("refresh_token_enc"):
        return []
    granted = set((row.get("scopes") or "").split())
    return [s for s in scope(provider).split() if s not in granted]


class ConnectionProblem(Exception):
    """Raised with a message that is safe to show the owner (and to let the model repeat)."""


class NotConnected(ConnectionProblem):
    pass


def configured() -> bool:
    return bool(os.getenv("GOOGLE_CLIENT_ID", "").strip() and os.getenv("GOOGLE_CLIENT_SECRET", "").strip())


def redirect_uri() -> str:
    return f"{api_base()}/connections/google/callback"


def _client_form() -> dict:
    return {"client_id": os.getenv("GOOGLE_CLIENT_ID", "").strip(), "client_secret": os.getenv("GOOGLE_CLIENT_SECRET", "").strip()}


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def _service(provider: str) -> dict:
    if provider not in SERVICES:
        raise ConnectionProblem("unknown service")
    return SERVICES[provider]


def email_allowed(email: str, hosted_domain: str = "") -> bool:
    email = (email or "").lower().strip()
    if not email or "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1]
    return not any(domain == d or domain.endswith("." + d) or (hosted_domain or "").lower() == d for d in BLOCKED_DOMAINS)


def id_token_claims(id_token: str) -> dict:
    """Payload of the ID token Google returned DIRECTLY from its token endpoint over TLS (no signature check is needed for that channel)."""
    try:
        part = id_token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except Exception:
        return {}


async def start(user_id: str, provider: str, db=None) -> str:
    svc = _service(provider)
    if not configured():
        raise ConnectionProblem("Google is not set up on the server yet (GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)")
    crypto._fernet(provider)                                  # fail before writing anything when the encryption key is missing
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
    await asyncio.to_thread(store.save, user_id, provider, db, scopes=scope(provider), pending_state=state,
                            pending_verifier_enc=crypto.encrypt(provider, verifier),
                            pending_expires_at=(datetime.now(timezone.utc) + timedelta(minutes=PENDING_MINUTES)).isoformat())
    return AUTH_URL + "?" + urlencode({
        "response_type": "code", "client_id": _client_form()["client_id"], "redirect_uri": redirect_uri(), "scope": f"openid email {scope(provider)}",
        "code_challenge": _challenge(verifier), "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})


async def _revoke_token(token: str, http: httpx.AsyncClient | None = None) -> None:
    try:
        if http is not None:
            await http.post(REVOKE_URL, data={"token": token}, timeout=10)
        else:
            async with httpx.AsyncClient() as h:
                await h.post(REVOKE_URL, data={"token": token}, timeout=10)
    except Exception:
        pass


async def finish(state: str, code: str, http: httpx.AsyncClient | None = None, db=None) -> tuple[str, str]:
    """The browser came back with ?code&state. Returns (user_id, provider). The state is single use: cleared whatever happens next."""
    row = await asyncio.to_thread(store.find_pending, state, db) if state else None
    if not row or row.get("provider") not in SERVICES:          # a state issued for another provider (Notion) is not Google's to finish
        raise ConnectionProblem("unknown or already used authorisation")
    user_id, provider = row["user_id"], row["provider"]
    await asyncio.to_thread(store.save, user_id, provider, db, pending_state=None, pending_verifier_enc=None, pending_expires_at=None)
    expires = datetime.fromisoformat(str(row["pending_expires_at"]).replace("Z", "+00:00")) if row.get("pending_expires_at") else None
    if not expires or expires < datetime.now(timezone.utc):
        raise ConnectionProblem("the authorisation expired; start again")
    verifier = crypto.decrypt(provider, row.get("pending_verifier_enc") or "")
    if not verifier:
        raise ConnectionProblem("the authorisation could not be read; start again")
    own = http is None
    http = http or httpx.AsyncClient()
    try:
        r = await http.post(TOKEN_URL, timeout=15, data={**_client_form(), "grant_type": "authorization_code", "code": code,
                                                         "redirect_uri": redirect_uri(), "code_verifier": verifier})
        if r.status_code >= 300:
            raise ConnectionProblem(f"Google refused the sign-in ({r.status_code})")
        data = r.json()
        claims = id_token_claims(data.get("id_token", ""))
        email = claims.get("email", "")
        if not email_allowed(email, claims.get("hd", "")):
            for tok in (data.get("refresh_token"), data.get("access_token")):
                if tok:
                    await _revoke_token(tok, http)
            raise ConnectionProblem("Personal Google accounts only")
        if not data.get("refresh_token"):
            raise ConnectionProblem("Google did not return a refresh token; remove JARVIS from your Google account's connected apps and connect again")
        await asyncio.to_thread(store.save, user_id, provider, db, refresh_token_enc=crypto.encrypt(provider, data["refresh_token"]),
                                account_email=email, status="connected", connected_at=datetime.now(timezone.utc).isoformat(), last_error=None,
                                # what Google actually granted (the owner can untick a scope on the consent screen); falls back to what was asked
                                scopes=data.get("scope") or row.get("scopes"))
        if data.get("access_token"):
            _access[(user_id, provider)] = (data["access_token"], time.time() + float(data.get("expires_in", 3000)) - 60)
    finally:
        if own:
            await http.aclose()
    return user_id, provider


async def access_token(user_id: str, provider: str, http: httpx.AsyncClient | None = None, db=None, force: bool = False) -> str:
    cached = _access.get((user_id, provider))
    if cached and cached[1] > time.time() and not force:
        return cached[0]
    row = await asyncio.to_thread(store.get, user_id, provider, db)
    label = _service(provider)["label"]
    if row.get("status") == "needs_reconnect":
        raise NotConnected(f"{label} needs to be reconnected: open Settings and reconnect it")
    try:
        refresh = crypto.decrypt(provider, row["refresh_token_enc"]) if row.get("refresh_token_enc") else None
    except crypto.KeyMissing:
        # This process has no PORTFOLIO_TOKEN_KEY (e.g. a local run): a tool must say so, never raise into the graph.
        raise ConnectionProblem(f"{label} cannot be used from here: this server has no connection key. Say so; do not guess") from None
    if not refresh:
        if row.get("refresh_token_enc"):               # a token IS stored but cannot be read (the server's key changed): that is not "never connected"
            raise NotConnected(f"{label}: Reconnect needed in Settings (the stored connection can no longer be read)")
        raise NotConnected(f"{label} is not connected: open Settings and connect it")
    own = http is None
    http = http or httpx.AsyncClient()
    try:
        r = await http.post(TOKEN_URL, timeout=15, data={**_client_form(), "grant_type": "refresh_token", "refresh_token": refresh})
    finally:
        if own:
            await http.aclose()
    if r.status_code in (400, 401):
        _access.pop((user_id, provider), None)
        error = _oauth_error(r)
        if error != "invalid_grant":
            # NOT the owner's token: this server's own Google client is wrong (invalid_client / unauthorized_client: e.g. the voice worker holds a
            # different GOOGLE_CLIENT_ID/SECRET than the API that issued the token). Keep the stored token; clearing it here disconnected Gmail for
            # every surface on 2026-12-09 and 2026-12-13. The error code is Google's fixed vocabulary, safe to log.
            logger.error("[connections] %s refresh refused with %s: this server's Google client does not match the one that issued the token", provider, error or r.status_code)
            raise ConnectionProblem(f"{label} could not be used from here (this server's Google settings do not match). The connection itself is kept; say so, do not guess")
        # invalid_grant = the token itself was revoked or has expired: stop, do not loop; the owner reconnects
        await asyncio.to_thread(store.clear_secret, user_id, provider, db, "needs_reconnect", "revoked or expired")
        raise NotConnected(f"{label} access was revoked or expired: open Settings and reconnect it")
    if r.status_code >= 300:
        raise ConnectionProblem(f"{label} could not be reached right now ({r.status_code})")
    data = r.json()
    _access[(user_id, provider)] = (data["access_token"], time.time() + float(data.get("expires_in", 3000)) - 60)
    return data["access_token"]


def _oauth_error(r) -> str:
    try:
        error = r.json().get("error", "")
    except Exception:
        return ""
    return error if isinstance(error, str) and error.replace("_", "").isalpha() else ""     # a short code only, never free text


async def disconnect(user_id: str, provider: str, http: httpx.AsyncClient | None = None, db=None) -> None:
    """Revoke at Google (best effort), then forget the token."""
    row = await asyncio.to_thread(store.get, user_id, provider, db)
    refresh = crypto.decrypt(provider, row["refresh_token_enc"]) if row.get("refresh_token_enc") else None
    if refresh:
        await _revoke_token(refresh, http)
    _access.pop((user_id, provider), None)
    await asyncio.to_thread(store.clear_secret, user_id, provider, db, "pending", None)
    await asyncio.to_thread(store.save, user_id, provider, db, account_email=None, connected_at=None)


async def call(user_id: str, provider: str, method: str, url: str, http: httpx.AsyncClient | None = None, db=None,
               extra_headers: dict | None = None, **kwargs):
    """Authorised request; one retry with a fresh token on 401. Returns the httpx response (caller checks status)."""
    own = http is None
    http = http or httpx.AsyncClient()
    try:
        for attempt in (0, 1):
            token = await access_token(user_id, provider, http, db, force=bool(attempt))
            r = await http.request(method, url, headers={**(extra_headers or {}), "Authorization": f"Bearer {token}"}, timeout=15, **kwargs)
            if r.status_code != 401 or attempt:
                return r
    finally:
        if own:
            await http.aclose()
