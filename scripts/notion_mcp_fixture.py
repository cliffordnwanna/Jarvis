"""Notion hosted MCP (https://mcp.notion.com/mcp): sign in once on THIS machine, list the tools the server offers, write the snapshot fixture,
and report the token cost of the full tool list against the allowlist. Batch 3 spike, and later the way to refresh the fixture.

    venv\\Scripts\\python.exe scripts\\notion_mcp_fixture.py            (opens the browser for Notion's consent page; you approve)

What it does, in order: reads Notion's public OAuth metadata; registers a throwaway public client (PKCE, no secret) with a loopback redirect
(http://127.0.0.1:8765/callback); opens the consent page; catches the code on the loopback port; exchanges it for an access token that stays
in this process's memory (never printed, never written); calls initialize + tools/list only (no tool is CALLED, nothing in the workspace is
read or changed); writes backend/tests/fixtures/notion_mcp_tools.json (tool names, descriptions and input schemas only); prints the report.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import http.server
import json
import pathlib
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser

import httpx

MCP_URL = "https://mcp.notion.com/mcp"
ORIGIN = "https://mcp.notion.com"
PORT = 8765
REDIRECT = f"http://127.0.0.1:{PORT}/callback"
ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "backend" / "tests" / "fixtures" / "notion_mcp_tools.json"
# The Batch 3 default allowlist (owner's addendum, 2026-12-14). notion-ai-search only if the server offers it on this plan.
ALLOWLIST = ["notion-search", "notion-ai-search", "notion-fetch", "notion-create-pages", "notion-update-page",
             "notion-create-comment", "notion-get-self"]


def _challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


class _Catch(http.server.BaseHTTPRequestHandler):
    result: dict = {}

    def do_GET(self):  # noqa: N802
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if urllib.parse.urlparse(self.path).path == "/callback":
            _Catch.result = {k: v[0] for k, v in q.items()}
            body = b"Notion sign-in received. You can close this tab and return to the terminal."
        else:
            body = b"Not found"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):        # silence: the query string holds the one-time code
        pass


async def sign_in() -> str:
    async with httpx.AsyncClient(timeout=20) as h:
        resource = (await h.get(f"{ORIGIN}/.well-known/oauth-protected-resource")).json()
        issuer = resource["authorization_servers"][0].rstrip("/")
        meta = (await h.get(f"{issuer}/.well-known/oauth-authorization-server")).json()
        reg = await h.post(meta["registration_endpoint"], json={
            "client_name": "JARVIS (local spike)", "redirect_uris": [REDIRECT], "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"})
        if reg.status_code >= 300:
            raise SystemExit(f"client registration refused ({reg.status_code})")
        client_id = reg.json()["client_id"]
        verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(32)
        url = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode({
            "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT, "scope": "default",
            "code_challenge": _challenge(verifier), "code_challenge_method": "S256", "state": state})

        server = http.server.HTTPServer(("127.0.0.1", PORT), _Catch)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print("Opening Notion's consent page. Approve it for your PERSONAL workspace.")
        print("If no browser opens, paste this address into one:\n" + url + "\n")
        webbrowser.open(url)
        deadline = time.time() + 300
        while not _Catch.result and time.time() < deadline:
            await asyncio.sleep(0.5)
        server.shutdown()
        got = _Catch.result
        if not got:
            raise SystemExit("no answer from the consent page within 5 minutes")
        if got.get("error"):
            raise SystemExit(f"Notion returned an error: {got.get('error')}")
        if got.get("state") != state:
            raise SystemExit("state mismatch: ignoring this sign-in")
        tok = await h.post(meta["token_endpoint"], data={"grant_type": "authorization_code", "code": got["code"], "redirect_uri": REDIRECT,
                                                         "client_id": client_id, "code_verifier": verifier})
        if tok.status_code >= 300:
            raise SystemExit(f"token exchange refused ({tok.status_code})")
        data = tok.json()
        print(f"signed in: access token received ({'with' if data.get('refresh_token') else 'WITHOUT'} a refresh token; "
              f"expires in {data.get('expires_in', '?')} s). Neither is printed or stored.")
        return data["access_token"]


async def list_tools(token: str) -> list[dict]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(MCP_URL, headers={"Authorization": f"Bearer {token}"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print(f"server: {getattr(init.serverInfo, 'name', '?')} {getattr(init.serverInfo, 'version', '?')}, protocol {init.protocolVersion}")
            tools, cursor = [], None
            while True:
                page = await session.list_tools(cursor) if cursor else await session.list_tools()
                tools += [{"name": t.name, "description": t.description or "", "input_schema": t.inputSchema} for t in page.tools]
                cursor = getattr(page, "nextCursor", None)
                if not cursor:
                    return tools


def tokens(tools: list[dict]) -> int:
    """Approximate prompt tokens of these tools as OpenAI function definitions (o200k_base over the JSON). OpenAI's own formatting differs a
    little; use it to compare lists, not as an exact bill."""
    import tiktoken
    enc = tiktoken.get_encoding("o200k_base")
    return sum(len(enc.encode(json.dumps({"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                                          "parameters": t["input_schema"]}}, ensure_ascii=False)))
               for t in tools)


PROBE_DIR = pathlib.Path.home() / "Backups" / "jarvis" / "notion_probe"     # outside the repo: raw responses hold the owner's own notes


async def probe(token: str) -> None:
    """--probe: READ-ONLY calls to record the real response shapes the wrappers parse. Nothing is created or changed."""
    import re
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    out = []

    async def call(session, name, args):
        r = await session.call_tool(name, args)
        rec = {"tool": name, "args": args, "isError": getattr(r, "isError", False),
               "structured": getattr(r, "structuredContent", None),
               "text": [getattr(b, "text", None) for b in (r.content or [])]}
        out.append(rec)
        return "\n".join(t for t in rec["text"] if t)

    async with streamablehttp_client(MCP_URL, headers={"Authorization": f"Bearer {token}"}) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            await call(session, "notion-get-self", {})
            found = await call(session, "notion-search", {"query": "JARVIS Notes", "page_size": 5})
            urls = re.findall(r"https://[^\s\"'<>)]+", found)
            db = urls[0] if urls else None
            if db:
                fetched = await call(session, "notion-fetch", {"id": db})
                ds = re.search(r"collection://[0-9a-f-]+", fetched)
                if ds:
                    await call(session, "notion-query-data-sources", {"data": {"mode": "rows", "data_source_url": ds.group(0), "limit": 5}})
            hits = await call(session, "notion-search", {"query": "plumber", "query_type": "internal", "page_size": 5})
            page = re.findall(r"https://[^\s\"'<>)]+", hits)
            if page:
                await call(session, "notion-fetch", {"id": page[0]})
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    path = PROBE_DIR / f"probe-{time.strftime('%Y%m%d-%H%M%S')}.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print(f"probe: {len(out)} read-only calls recorded in {path}")


async def main() -> int:
    token = await sign_in()
    if "--probe" in sys.argv:
        await probe(token)
        return 0
    tools = await list_tools(token)
    del token
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps({"server": MCP_URL, "recorded": time.strftime("%Y-%m-%d"), "tools": tools}, indent=1, ensure_ascii=False) + "\n",
                       encoding="utf-8", newline="\n")
    names = [t["name"] for t in tools]
    allowed = [t for t in tools if t["name"] in ALLOWLIST]
    print(f"\n{len(tools)} tools offered:")
    for t in tools:
        props = ", ".join(sorted((t["input_schema"] or {}).get("properties", {}).keys()))
        print(f"  {'*' if t['name'] in ALLOWLIST else ' '} {t['name']}({props})")
    print(f"\nnotion-ai-search offered: {'YES' if 'notion-ai-search' in names else 'NO'}")
    missing = [n for n in ALLOWLIST if n not in names]
    print(f"allowlisted names not offered: {missing or 'none'}")
    print(f"token cost (approx.): full list {tokens(tools)} tokens, allowlist ({len(allowed)} tools) {tokens(allowed)} tokens")
    print(f"fixture written: {FIXTURE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
