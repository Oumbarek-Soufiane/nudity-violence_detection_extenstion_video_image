"""HTTP API, escalation to Gemini, safe URL fetching, metrics and dashboard."""
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.escalation import GeminiEscalator
from app.fetch import FetchError, check_public, fetch_image
from app.main import create_app
from tests.conftest import png

SAFE, NUDE, UNSURE = png((10, 10, 10)), png((220, 10, 10)), png((90, 10, 10))


@pytest.fixture
def client(make_service, settings):
    with TestClient(create_app(service=make_service(), settings=settings)) as c:
        yield c


def gemini(answer: dict | str, status=200):
    text = answer if isinstance(answer, str) else json.dumps(answer)
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(status, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    esc = GeminiEscalator("test-key", "gemini-test", 5, client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    return esc, calls


# ── Endpoints ─────────────────────────────────────────────────
def test_upload_a_file(client):
    r = client.post("/v1/moderate/file", files={"file": ("a.png", SAFE, "image/png")})
    assert r.status_code == 200
    body = r.json()
    assert body["decision"] == "safe" and body["source"] == "local"
    assert set(body["scores"]) == {"nudity", "violence"}


def test_send_base64(client):
    r = client.post("/v1/moderate", json={"image_base64": base64.b64encode(NUDE).decode()})
    assert r.json()["decision"] == "block" and r.json()["category"] == "nudity"


def test_second_identical_request_is_a_cache_hit(client):
    client.post("/v1/moderate/file", files={"file": ("a.png", SAFE, "image/png")})
    r = client.post("/v1/moderate/file", files={"file": ("b.png", SAFE, "image/png")})
    assert r.json()["source"] == "cache"


@pytest.mark.parametrize("payload, status", [
    ({}, 400),
    ({"image_base64": "aGk=", "image_url": "https://example.com/x.png"}, 400),
    ({"image_base64": "not base64!!"}, 400),
    ({"image_base64": base64.b64encode(b"hello").decode()}, 415),
])
def test_bad_requests(client, payload, status):
    assert client.post("/v1/moderate", json=payload).status_code == status


def test_empty_upload(client):
    assert client.post("/v1/moderate/file", files={"file": ("a.png", b"", "image/png")}).status_code == 400


def test_too_large_upload(make_service, settings):
    from dataclasses import replace
    small = replace(settings, max_image_bytes=100)
    with TestClient(create_app(service=make_service(s=small), settings=small)) as c:
        r = c.post("/v1/moderate/file", files={"file": ("a.png", SAFE, "image/png")})
    assert r.status_code == 413


def test_private_url_is_refused(client):
    r = client.post("/v1/moderate", json={"image_url": "http://127.0.0.1:8080/admin.png"})
    assert r.status_code == 400 and "private" in r.json()["detail"]


def test_health_metrics_stats_and_dashboard(client):
    client.post("/v1/moderate/file", files={"file": ("a.png", SAFE, "image/png")})
    client.post("/v1/moderate/file", files={"file": ("a.png", SAFE, "image/png")})
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json()["ready"] is True
    metrics = client.get("/metrics").text
    assert 'moderation_requests_total{decision="safe",source="cache"} 1.0' in metrics
    assert "moderation_batch_size_bucket" in metrics
    stats = client.get("/stats").json()
    assert stats["totals"]["paid_calls_avoided"] == 2
    assert stats["share"]["cache"] == 0.5
    assert "SafeSurf moderation service" in client.get("/dashboard").text


# ── Escalation ────────────────────────────────────────────────
@pytest.mark.asyncio
async def test_uncertain_image_goes_to_gemini(make_service):
    esc, calls = gemini("```json\n{\"isSafe\": false, \"category\": \"violence\", \"reason\": \"fight\"}\n```")
    svc = make_service(escalator=esc)
    await svc.start()
    r = await svc.moderate(UNSURE, "image/png")
    again = await svc.moderate(UNSURE, "image/png")
    await svc.stop()
    assert (r["decision"], r["category"], r["source"]) == ("block", "violence", "escalated")
    assert again["source"] == "cache" and len(calls) == 1
    part = calls[0]["contents"][0]["parts"][1]["inline_data"]
    assert part["mime_type"] == "image/png" and base64.b64decode(part["data"]) == UNSURE


@pytest.mark.asyncio
async def test_confident_images_never_reach_gemini(make_service):
    esc, calls = gemini({"isSafe": True, "category": "safe", "reason": ""})
    svc = make_service(escalator=esc)
    await svc.start()
    await svc.moderate(SAFE)
    await svc.moderate(NUDE)
    await svc.stop()
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, status", [("not json at all", 200), ({"isSafe": True}, 500)])
async def test_gemini_failure_keeps_the_image_blurred(make_service, answer, status):
    esc, _ = gemini(answer, status)
    svc = make_service(escalator=esc)
    await svc.start()
    r = await svc.moderate(UNSURE)
    await svc.stop()
    assert r["decision"] == "uncertain" and r["source"] == "local"
    assert "second opinion unavailable" in r["reason"]


# ── URL fetching (SSRF protection) ────────────────────────────
@pytest.mark.asyncio
@pytest.mark.parametrize("url, addr", [
    ("http://localhost/x.png", "127.0.0.1"),
    ("http://internal.example/x.png", "10.0.0.5"),
    ("http://metadata.example/latest", "169.254.169.254"),
    ("http://v6.example/x.png", "::1"),
])
async def test_private_addresses_are_blocked(url, addr):
    async def resolve(host):
        return [addr]
    with pytest.raises(FetchError):
        await check_public(url, resolve=resolve)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.com/x.png", "gopher://x"])
async def test_only_http_and_https(url):
    with pytest.raises(FetchError):
        await check_public(url)


@pytest.mark.asyncio
async def test_redirect_to_a_private_address_is_blocked():
    def handler(request):
        if request.url.host == "public.example":
            return httpx.Response(302, headers={"location": "http://private.example/secret"})
        return httpx.Response(200, content=SAFE)

    async def resolve(host):
        return ["93.184.216.34"] if host == "public.example" else ["10.1.2.3"]

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(FetchError, match="private"):
        await fetch_image("http://public.example/a.png", 10_000, 5, client=client, resolve=resolve)


@pytest.mark.asyncio
async def test_download_size_limit():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 5000)))

    async def resolve(host):
        return ["93.184.216.34"]
    with pytest.raises(FetchError, match="too large"):
        await fetch_image("https://cdn.example/big.png", 1000, 5, client=client, resolve=resolve)


@pytest.mark.asyncio
async def test_public_image_is_downloaded():
    client = httpx.AsyncClient(transport=httpx.MockTransport(
        lambda r: httpx.Response(200, content=SAFE, headers={"content-type": "image/png; charset=binary"})))

    async def resolve(host):
        return ["93.184.216.34"]
    data, mime = await fetch_image("https://cdn.example/a.png", 10_000, 5, client=client, resolve=resolve)
    assert data == SAFE and mime == "image/png"
