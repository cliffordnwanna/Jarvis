"""Shared OAuth 2.1 + PKCE steps for remote MCP servers (LivePortfolio, Notion): discovery, dynamic client registration, the authorize URL,
the code exchange and the refresh request. Storage and encryption stay with each provider (portfolio_oauth table; connections table for
Notion), because their rows differ. Nothing here logs a token or a code.
"""
from __future__ import annotations

import base64
import hashlib
from urllib.parse import urlencode, urlparse

import httpx


def challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


async def _get_json(http: httpx.AsyncClient, url: str) -> dict | None:
    try:
        r = await http.get(url, timeout=10)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


async def discover(http: httpx.AsyncClient, mcp_url: str, label: str, error: type[Exception]) -> dict:
    """The authorization server's metadata, found from the MCP server's protected-resource metadata (RFC 9728 / RFC 8414)."""
    origin = urlparse(mcp_url)
    resource = await _get_json(http, f"{origin.scheme}://{origin.netloc}/.well-known/oauth-protected-resource")
    issuers = (resource or {}).get("authorization_servers") or []
    if not issuers:
        raise error(f"{label} did not publish an authorization server")
    issuer = issuers[0].rstrip("/")
    meta = await _get_json(http, f"{issuer}/.well-known/oauth-authorization-server") or await _get_json(http, f"{issuer}/.well-known/openid-configuration")
    if not meta or not meta.get("authorization_endpoint") or not meta.get("token_endpoint"):
        raise error("could not read the authorization server's metadata")
    return meta


async def register(http: httpx.AsyncClient, meta: dict, redirect_uri: str, error: type[Exception], client_name: str = "JARVIS") -> dict:
    """Dynamic client registration (RFC 7591) as a public PKCE client. Returns {"client_id", "client_secret"?}."""
    if not meta.get("registration_endpoint"):
        raise error("the authorization server does not allow dynamic client registration")
    r = await http.post(meta["registration_endpoint"], timeout=15, json={
        "client_name": client_name, "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none"})
    if r.status_code >= 300 or not r.json().get("client_id"):
        raise error(f"client registration was refused ({r.status_code})")
    return r.json()


def authorize_url(meta: dict, client_id: str, redirect_uri: str, scope: str, verifier: str, state: str) -> str:
    return meta["authorization_endpoint"] + "?" + urlencode({
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": scope,
        "code_challenge": challenge(verifier), "code_challenge_method": "S256", "state": state})


def oauth_error(r) -> str:
    """Google/RFC 6749 error code from a token response: a short code only, never free text."""
    try:
        error = r.json().get("error", "")
    except Exception:
        return ""
    return error if isinstance(error, str) and error.replace("_", "").isalpha() else ""
