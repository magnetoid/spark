"""Fetch the readable text of a public web page (for "write a post about this URL").

Only http(s) URLs whose host resolves to a public address are fetched, and every redirect
hop is checked the same way, so a crafted URL cannot make the server read its own
services (metadata endpoints, Redis, the database) and hand the text to the AI.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from urllib.parse import urlsplit

import httpx

MAX_HOPS = 5
MAX_BYTES = 3 * 1024 * 1024  # enough for any article, not a video file
TOTAL_SECONDS = 20
MAX_CHARS = 20000
BLOCKED_HOSTS = {"localhost", "metadata.google.internal"}


def _public_ip(ip: str) -> bool:
    addr = ipaddress.ip_address(ip)
    if addr.version == 6 and addr.ipv4_mapped is not None:
        return _public_ip(str(addr.ipv4_mapped))
    # is_global also rules out shared address space (100.64.0.0/10: carrier NAT, Tailscale and
    # some cloud metadata addresses), which is neither "private" nor public
    return addr.is_global and not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def is_public_url(url: str) -> bool:
    """True when `url` is http(s) and its host name resolves only to public addresses."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    host = parts.hostname.lower().rstrip(".")
    if host in BLOCKED_HOSTS or host.endswith((".localhost", ".internal", ".local")):
        return False
    try:
        return _public_ip(host)  # a literal address
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return bool(infos) and all(_public_ip(info[4][0]) for info in infos)


def _readable(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|nav|footer|header|noscript)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", text).strip()[:MAX_CHARS]


async def fetch_page_text(url: str, http: httpx.AsyncClient | None = None) -> str | None:
    """Readable text of a public page, or None when it is not public or not reachable.
    Streams at most MAX_BYTES and gives up after TOTAL_SECONDS, so a slow or huge page cannot hold a request."""
    import asyncio

    if not await asyncio.to_thread(is_public_url, url):
        return None
    own = http is None
    http = http or httpx.AsyncClient(timeout=15, follow_redirects=False)
    headers = {"User-Agent": "Spark/1.0 (+https://github.com/magnetoid/spark)"}
    try:
        async with asyncio.timeout(TOTAL_SECONDS):
            for _ in range(MAX_HOPS):
                async with http.stream("GET", url, headers=headers, follow_redirects=False) as resp:
                    if resp.is_redirect:
                        url = (
                            str(resp.next_request.url)
                            if resp.next_request
                            else resp.headers.get("location", "")
                        )
                        if not await asyncio.to_thread(is_public_url, url):
                            return None
                        continue
                    if resp.status_code >= 400:
                        return None
                    chunks, size = [], 0
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                        size += len(chunk)
                        if size >= MAX_BYTES:
                            break
                    body = b"".join(chunks)[:MAX_BYTES]
                    return _readable(body.decode(resp.encoding or "utf-8", errors="replace"))
            return None
    except (httpx.HTTPError, TimeoutError):
        return None
    finally:
        if own:
            await http.aclose()


async def fetch_file(
    url: str, max_bytes: int, http: httpx.AsyncClient | None = None
) -> tuple[bytes, str] | str:
    """Download a public file (for importing media by URL): (bytes, declared type), or the reason
    it could not be used. Same address checks as pages, every redirect hop included."""
    import asyncio

    if not await asyncio.to_thread(is_public_url, url):
        return "not a public web address"
    own = http is None
    http = http or httpx.AsyncClient(timeout=15, follow_redirects=False)
    headers = {"User-Agent": "Spark/1.0 (+https://github.com/magnetoid/spark)"}
    try:
        async with asyncio.timeout(30):  # a picture or a short video
            for _ in range(MAX_HOPS):
                async with http.stream("GET", url, headers=headers, follow_redirects=False) as resp:
                    if resp.is_redirect:
                        url = (
                            str(resp.next_request.url)
                            if resp.next_request
                            else resp.headers.get("location", "")
                        )
                        if not await asyncio.to_thread(is_public_url, url):
                            return "redirects to an address that is not public"
                        continue
                    if resp.status_code >= 400:
                        return f"the server answered {resp.status_code}"
                    chunks, size = [], 0
                    async for chunk in resp.aiter_bytes():
                        chunks.append(chunk)
                        size += len(chunk)
                        if size > max_bytes:
                            return f"larger than {max_bytes // (1024 * 1024)} MB"
                    kind = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
                    return b"".join(chunks), kind
            return "too many redirects"
    except (httpx.HTTPError, TimeoutError):
        return "could not be downloaded"
    finally:
        if own:
            await http.aclose()
