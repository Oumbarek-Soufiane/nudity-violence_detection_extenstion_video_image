"""The moderation pipeline: cache → coalesce → batched local models → escalation."""
from __future__ import annotations

import asyncio
import io
import time
from typing import Optional, Sequence

from PIL import Image, UnidentifiedImageError

from .batcher import MicroBatcher, QueueFull
from .cache import Cache, SingleFlight, image_key
from .config import Settings
from .escalation import EscalationError, GeminiEscalator
from .metrics import Metrics
from .models import BatchModel
from .policy import UNCERTAIN, decide

MAX_PIXELS = 40_000_000  # refuse decompression bombs


class InvalidImage(Exception):
    pass


class Overloaded(Exception):
    pass


def decode(data: bytes) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        if img.width * img.height > MAX_PIXELS:
            raise InvalidImage("Image dimensions are too large")
        img.draft("RGB", (448, 448))  # fast JPEG downscale while decoding
        return img.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise InvalidImage("Not a readable image") from exc


class ModerationService:
    def __init__(self, settings: Settings, nudity: BatchModel, violence: Optional[BatchModel],
                 cache: Cache, metrics: Metrics, escalator: Optional[GeminiEscalator] = None):
        self.s, self.nudity, self.violence = settings, nudity, violence
        self.cache, self.metrics, self.escalator = cache, metrics, escalator
        self.flight = SingleFlight()
        self.batcher = MicroBatcher(self._score_batch, settings.max_batch, settings.max_wait_ms,
                                    settings.queue_size, on_batch=metrics.observe_batch)

    def _score_batch(self, images: Sequence[Image.Image]) -> list[dict]:
        n = self.nudity.score(images)
        v = self.violence.score(images) if self.violence else [None] * len(images)
        return [{"nudity": a, "violence": b} for a, b in zip(n, v)]

    async def start(self) -> None:
        self.batcher.start()

    async def stop(self) -> None:
        await self.batcher.stop()

    async def moderate(self, data: bytes, mime_type: str = "image/jpeg") -> dict:
        started = time.perf_counter()
        key = image_key(data, self.s.model_version)
        try:
            cached = await self.cache.get(key) if self.s.cache_enabled else None
            if cached is not None:
                return self._finish(cached, "cache", started)
            result, shared = await self.flight.do(key, lambda: self._analyse(data, mime_type, key))
            return self._finish(result, "coalesced" if shared else result["source"], started)
        except (InvalidImage, Overloaded) as exc:
            self.metrics.observe_error(type(exc).__name__, time.perf_counter() - started)
            raise

    async def _analyse(self, data: bytes, mime_type: str, key: str) -> dict:
        image = await asyncio.to_thread(decode, data)   # keep the event loop free while decoding
        try:
            scores = await self.batcher.submit(image)
        except QueueFull:
            raise Overloaded() from None
        verdict = decide(scores["nudity"], scores["violence"], self.s)
        source = "local"
        if verdict["decision"] == UNCERTAIN and self.escalator is not None:
            try:
                verdict = await self.escalator.classify(data, mime_type)
                source = "escalated"
                self.metrics.escalations.labels("ok").inc()
            except EscalationError as exc:
                self.metrics.escalations.labels("failed").inc()
                verdict = {**verdict, "reason": f"{verdict['reason']}; second opinion unavailable ({exc})"}
        result = {**verdict, "scores": {k: (round(v, 4) if v is not None else None) for k, v in scores.items()},
                  "source": source, "model_version": self.s.model_version}
        # With a second opinion available, uncertain results are not cached, so they get
        # another chance once escalation works again. Without one, the answer cannot change.
        cacheable = result["decision"] != UNCERTAIN or self.escalator is None
        if self.s.cache_enabled and cacheable:
            await self.cache.set(key, result)
        return result

    def _finish(self, result: dict, source: str, started: float) -> dict:
        seconds = time.perf_counter() - started
        self.metrics.observe_request(source, result["decision"], seconds)
        return {**result, "source": source, "latency_ms": round(seconds * 1000, 2)}
