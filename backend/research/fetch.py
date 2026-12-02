"""Fetch one web page as plain text, safely. The page is UNTRUSTED DATA: it is never an instruction and never gets tools.

Protections: http/https only, ports 80/443 only, no credentials in the URL, every address the host resolves to must be public (no loopback, private,
link-local, metadata, multicast), redirects followed by hand (max 3) with every hop re-checked, a hard size cap while streaming, a timeout, text
content types only, no cookies.

Residual risk, stated plainly: the address is checked before the request, and the HTTP client then resolves the name again. A hostile DNS server
could answer differently the second time (DNS rebinding). Pinning the connection to the checked address needs a custom transport and is not done in
Phase 1; the API host has no private network of its own to reach, and cloud metadata addresses are blocked by the check above.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import httpx

MAX_BYTES = 600_000
MAX_TEXT_CHARS = 60_000
MAX_REDIRECTS = 3
TIMEOUT = httpx.Timeout(8.0, connect=4.0)
USER_AGENT = "JarvisResearch/1.0 (+personal assistant; read-only)"
TEXT_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class FetchError(Exception):
    """A reason a page could not be used, short enough to show the user."""


@dataclass
class Page:
    url: str          # final URL after redirects
    title: str
    text: str


def _public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


async def _resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({info[4][0] for info in infos})


async def check_url(url: str) -> None:
    """Raises FetchError unless the URL is safe to request."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError("only http and https links are fetched")
    if parts.username or parts.password:
        raise FetchError("links with credentials are not fetched")
    host = parts.hostname
    if not host:
        raise FetchError("no host in the link")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise FetchError("bad port") from None
    if port not in (80, 443):
        raise FetchError("unusual port refused")
    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        try:
            addresses = await _resolve(host, port)
        except OSError:
            raise FetchError("the address could not be resolved") from None
    if not addresses or not all(_public(a) for a in addresses):
        raise FetchError("that address is not on the public internet")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "head"}
    BLOCK = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP and tag != "head":
            self._skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP and tag != "head" and self._skip:
            self._skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """(title, text): visible text only, whitespace collapsed, paragraph breaks kept."""
    parser = _Text()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        pass
    lines = (re.sub(r"[ \t\r\f\v ]+", " ", chunk).strip() for chunk in "".join(parser.parts).split("\n"))
    text = "\n".join(line for line in lines if line)
    return re.sub(r"\s+", " ", parser.title).strip(), text[:MAX_TEXT_CHARS]


async def fetch_page(url: str, client: httpx.AsyncClient | None = None) -> Page:
    own = client is None
    client = client or httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, headers={"User-Agent": USER_AGENT, "Accept": "text/html,text/plain;q=0.9"})
    try:
        current = url
        for _hop in range(MAX_REDIRECTS + 1):
            await check_url(current)
            try:
                async with client.stream("GET", current) as response:
                    if response.status_code in (301, 302, 303, 307, 308):
                        location = response.headers.get("location")
                        if not location:
                            raise FetchError("redirect without a destination")
                        current = urljoin(current, location)
                        continue
                    if response.status_code != 200:
                        raise FetchError(f"the site answered {response.status_code}")
                    ctype = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    if ctype not in TEXT_TYPES:
                        raise FetchError(f"not a text page ({ctype or 'unknown type'})")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            break      # a long page is read up to the cap, not refused
                    encoding = response.encoding or "utf-8"
            except httpx.HTTPError as exc:
                raise FetchError(f"could not reach the site ({type(exc).__name__})") from None
            text = bytes(body).decode(encoding, errors="replace")
            if ctype == "text/plain":
                title, plain = "", re.sub(r"[ \t]+", " ", text)[:MAX_TEXT_CHARS]
            else:
                title, plain = html_to_text(text)
            if len(plain) < 200:
                raise FetchError("the page had almost no readable text")
            return Page(url=current, title=title, text=plain)
        raise FetchError("too many redirects")
    finally:
        if own:
            await client.aclose()
