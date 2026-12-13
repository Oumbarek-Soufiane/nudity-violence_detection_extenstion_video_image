"""HTTP API for the SafeSurf moderation service."""
from __future__ import annotations

import base64
import binascii
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from .cache import MemoryCache, NoCache, RedisCache
from .config import Settings
from .escalation import GeminiEscalator
from .fetch import FetchError, fetch_image
from .metrics import Metrics
from .service import InvalidImage, ModerationService, Overloaded

STATIC = os.path.join(os.path.dirname(__file__), "static")


class ModerateJSON(BaseModel):
    image_base64: Optional[str] = None
    image_url: Optional[str] = None
    mime_type: Optional[str] = None


def build_service(settings: Settings, metrics: Metrics) -> ModerationService:
    from .models.nudity import NudityModel

    nudity = NudityModel(threads=settings.inference_threads)
    violence = None
    if settings.violence_model == "clip":
        from .models.violence import ViolenceModel
        violence = ViolenceModel(settings.model_dir, threads=settings.inference_threads)
    if not settings.cache_enabled:
        cache = NoCache()
    elif settings.redis_url:
        import redis.asyncio as redis
        cache = RedisCache(redis.from_url(settings.redis_url), settings.cache_ttl_s)
    else:
        cache = MemoryCache(settings.memory_cache_items, settings.cache_ttl_s)
    escalator = (GeminiEscalator(settings.gemini_api_key, settings.gemini_model, settings.escalation_timeout_s)
                 if settings.gemini_api_key else None)
    return ModerationService(settings, nudity, violence, cache, metrics, escalator)


def create_app(service: Optional[ModerationService] = None, settings: Optional[Settings] = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = service or build_service(settings, Metrics())
        app.state.service = svc
        await svc.start()
        yield
        await svc.stop()

    app = FastAPI(title="SafeSurf Moderation Service", version="1.0.0", lifespan=lifespan)

    def svc(request: Request) -> ModerationService:
        return request.app.state.service

    async def run(request: Request, data: bytes, mime: str) -> dict:
        if len(data) == 0:
            raise HTTPException(400, "Empty image")
        if len(data) > settings.max_image_bytes:
            raise HTTPException(413, "Image is too large")
        try:
            return await svc(request).moderate(data, mime)
        except InvalidImage as exc:
            raise HTTPException(415, str(exc))
        except Overloaded:
            raise HTTPException(503, "Busy, retry shortly", headers={"Retry-After": "1"})

    @app.post("/v1/moderate/file")
    async def moderate_file(request: Request, file: UploadFile = File(...)):
        data = await file.read(settings.max_image_bytes + 1)
        return await run(request, data, file.content_type or "image/jpeg")

    @app.post("/v1/moderate")
    async def moderate_json(request: Request, body: ModerateJSON):
        if bool(body.image_base64) == bool(body.image_url):
            raise HTTPException(400, "Send exactly one of image_base64 or image_url")
        if body.image_base64:
            try:
                data = base64.b64decode(body.image_base64, validate=True)
            except (binascii.Error, ValueError):
                raise HTTPException(400, "image_base64 is not valid base64")
            return await run(request, data, body.mime_type or "image/jpeg")
        try:
            data, mime = await fetch_image(body.image_url, settings.max_image_bytes, settings.fetch_timeout_s,
                                           settings.allow_private_urls)
        except FetchError as exc:
            raise HTTPException(400, str(exc))
        return await run(request, data, body.mime_type or mime)

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request):
        s = svc(request)
        ready = s.batcher.depth < settings.queue_size
        return JSONResponse({"ready": ready, "queue_depth": s.batcher.depth}, status_code=200 if ready else 503)

    @app.get("/metrics")
    async def metrics(request: Request):
        m = svc(request).metrics
        m.queue_depth.set(svc(request).batcher.depth)
        return Response(generate_latest(m.registry), media_type=CONTENT_TYPE_LATEST)

    @app.get("/stats")
    async def stats(request: Request):
        s = svc(request)
        return {**s.metrics.window.summary(s.batcher.depth),
                "config": {"max_batch": settings.max_batch, "max_wait_ms": settings.max_wait_ms,
                           "cache": ("redis" if settings.redis_url else "memory") if settings.cache_enabled else "off",
                           "violence_model": settings.violence_model,
                           "escalation": "gemini" if settings.gemini_api_key else "off",
                           "model_version": settings.model_version}}

    @app.get("/")
    @app.get("/dashboard")
    async def dashboard():
        return FileResponse(os.path.join(STATIC, "dashboard.html"))

    return app


app = create_app()
