"""Download an image by URL without letting callers reach internal systems (SSRF).

Only http/https, only public IP addresses (checked after DNS resolution and again on
each redirect), a size cap, and a timeout.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx


class FetchError(Exception):
    pass


async def _resolve(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [i[4][0] for i in infos]


async def check_public(url: str, allow_private: bool = False, resolve=_resolve) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise FetchError("Only http and https image URLs are allowed")
    if allow_private:
        return
    try:
        addrs = await resolve(parsed.hostname)
    except OSError as exc:
        raise FetchError("Image host not found") from exc
    for a in addrs:
        if not ipaddress.ip_address(a.split("%")[0]).is_global:
            raise FetchError("Image URL points to a private or reserved address")


async def fetch_image(url: str, max_bytes: int, timeout_s: float, allow_private: bool = False,
                      client: httpx.AsyncClient | None = None, resolve=_resolve) -> tuple[bytes, str]:
    owned = client is None
    client = client or httpx.AsyncClient(timeout=timeout_s, follow_redirects=False)
    try:
        for _ in range(4):  # follow at most 3 redirects, re-checking each target
            await check_public(url, allow_private, resolve)
            async with client.stream("GET", url, headers={"User-Agent": "SafeSurf-Moderation/1.0"}) as r:
                if r.is_redirect and "location" in r.headers:
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code != 200:
                    raise FetchError(f"Image download failed ({r.status_code})")
                data = bytearray()
                async for chunk in r.aiter_bytes():
                    data += chunk
                    if len(data) > max_bytes:
                        raise FetchError("Image is too large")
                return bytes(data), r.headers.get("content-type", "image/jpeg").split(";")[0]
        raise FetchError("Too many redirects")
    except httpx.HTTPError as exc:
        raise FetchError("Image download failed") from exc
    finally:
        if owned:
            await client.aclose()
