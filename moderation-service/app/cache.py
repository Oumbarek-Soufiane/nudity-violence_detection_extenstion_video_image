"""Verdict cache keyed by the image's SHA-256, plus request coalescing.

- MemoryCache: in-process LRU with expiry (one replica, or tests).
- RedisCache: shared between replicas, so a verdict computed by one pod serves all.
- SingleFlight: identical images that arrive at the same time share one analysis.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Optional, Protocol


def image_key(data: bytes, model_version: str) -> str:
    return "mod:" + hashlib.sha256(model_version.encode() + b"\0" + data).hexdigest()


class Cache(Protocol):
    async def get(self, key: str) -> Optional[dict]: ...
    async def set(self, key: str, value: dict) -> None: ...


class NoCache:
    async def get(self, key: str) -> Optional[dict]:
        return None

    async def set(self, key: str, value: dict) -> None:
        return None


class MemoryCache:
    def __init__(self, max_items: int, ttl_s: int, clock: Callable[[], float] = time.monotonic):
        self.max_items, self.ttl_s, self.clock = max_items, ttl_s, clock
        self._items: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()

    async def get(self, key: str) -> Optional[dict]:
        hit = self._items.get(key)
        if hit is None:
            return None
        expires, value = hit
        if self.clock() >= expires:
            del self._items[key]
            return None
        self._items.move_to_end(key)
        return value

    async def set(self, key: str, value: dict) -> None:
        self._items[key] = (self.clock() + self.ttl_s, value)
        self._items.move_to_end(key)
        while len(self._items) > self.max_items:
            self._items.popitem(last=False)


class RedisCache:
    def __init__(self, client: Any, ttl_s: int):
        self.client, self.ttl_s = client, ttl_s

    async def get(self, key: str) -> Optional[dict]:
        raw = await self.client.get(key)
        return json.loads(raw) if raw else None

    async def set(self, key: str, value: dict) -> None:
        await self.client.set(key, json.dumps(value), ex=self.ttl_s)


class SingleFlight:
    """Run one coroutine per key at a time; concurrent callers await the same result."""

    def __init__(self):
        self._inflight: dict[str, asyncio.Future] = {}

    async def do(self, key: str, fn: Callable[[], Awaitable[dict]]) -> tuple[dict, bool]:
        """Returns (result, shared) where shared=True if another caller did the work."""
        fut = self._inflight.get(key)
        if fut is not None:
            return await asyncio.shield(fut), True
        fut = asyncio.get_running_loop().create_future()
        self._inflight[key] = fut
        try:
            result = await fn()
            fut.set_result(result)
            return result, False
        except BaseException as exc:
            fut.set_exception(exc)
            fut.exception()  # mark retrieved when nobody else is waiting
            raise
        finally:
            del self._inflight[key]
