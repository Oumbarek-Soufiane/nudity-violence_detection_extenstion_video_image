"""Policy, cache, coalescing, batching and back-pressure."""
import asyncio

import fakeredis.aioredis
import pytest

from app.batcher import MicroBatcher, QueueFull
from app.cache import MemoryCache, RedisCache, SingleFlight, image_key
from app.config import Settings
from app.policy import decide
from app.service import InvalidImage, Overloaded
from tests.conftest import png

pytestmark = pytest.mark.asyncio
S = Settings(nudity_block=0.5, nudity_safe=0.25, violence_block=0.6, violence_safe=0.25)


# ── Policy ────────────────────────────────────────────────────
@pytest.mark.parametrize("nudity, violence, expected", [
    (0.90, 0.10, ("block", "nudity")),
    (0.10, 0.80, ("block", "violence")),
    (0.10, 0.10, ("safe", "safe")),
    (0.30, 0.10, ("uncertain", "uncertain")),   # between the nudity thresholds
    (0.10, 0.40, ("uncertain", "uncertain")),   # between the violence thresholds
    (0.10, None, ("uncertain", "uncertain")),   # no violence model → cannot confirm safe
    (0.90, None, ("block", "nudity")),          # but can still block
])
async def test_policy(nudity, violence, expected):
    v = decide(nudity, violence, S)
    assert (v["decision"], v["category"]) == expected


# ── Cache ─────────────────────────────────────────────────────
async def test_cache_key_depends_on_bytes_and_model_version():
    assert image_key(b"a", "v1") != image_key(b"b", "v1")
    assert image_key(b"a", "v1") != image_key(b"a", "v2")
    assert image_key(b"a", "v1") == image_key(b"a", "v1")


async def test_memory_cache_expires_and_evicts_least_recent():
    now = [0.0]
    c = MemoryCache(max_items=2, ttl_s=10, clock=lambda: now[0])
    await c.set("a", {"v": 1}); await c.set("b", {"v": 2})
    await c.get("a")                     # a is now most recent
    await c.set("c", {"v": 3})           # evicts b
    assert await c.get("b") is None
    assert await c.get("a") == {"v": 1}
    now[0] = 11
    assert await c.get("a") is None      # expired


async def test_redis_cache_round_trip_with_ttl():
    client = fakeredis.aioredis.FakeRedis()
    c = RedisCache(client, ttl_s=60)
    await c.set("k", {"decision": "safe"})
    assert await c.get("k") == {"decision": "safe"}
    assert 0 < await client.ttl("k") <= 60


async def test_single_flight_runs_concurrent_duplicates_once():
    sf, calls = SingleFlight(), []

    async def work():
        calls.append(1)
        await asyncio.sleep(0.05)
        return {"ok": True}

    results = await asyncio.gather(*[sf.do("same", work) for _ in range(5)])
    assert len(calls) == 1
    assert [shared for _, shared in results].count(False) == 1


# ── Batching ──────────────────────────────────────────────────
async def test_concurrent_requests_are_batched_together():
    sizes = []
    b = MicroBatcher(lambda imgs: [{"i": i} for i in range(len(imgs))], max_batch=8, max_wait_ms=50,
                     queue_size=100, on_batch=lambda n, w, t: sizes.append(n))
    b.start()
    await asyncio.gather(*[b.submit(object()) for _ in range(20)])
    await b.stop()
    assert sizes == [8, 8, 4]


async def test_a_lone_request_is_not_held_longer_than_max_wait():
    b = MicroBatcher(lambda imgs: [{}] * len(imgs), max_batch=64, max_wait_ms=20, queue_size=10)
    b.start()
    loop = asyncio.get_running_loop()
    t = loop.time()
    await b.submit(object())
    await b.stop()
    assert loop.time() - t < 0.5


async def test_full_queue_refuses_immediately():
    b = MicroBatcher(lambda imgs: [{}] * len(imgs), max_batch=1, max_wait_ms=0, queue_size=2)
    # worker not started, so nothing drains the queue
    pending = [asyncio.ensure_future(b.submit(object())) for _ in range(2)]
    await asyncio.sleep(0)
    with pytest.raises(QueueFull):
        await b.submit(object())
    for p in pending:
        p.cancel()


async def test_a_failing_batch_fails_its_requests_but_the_worker_survives():
    calls = []

    def run(imgs):
        calls.append(len(imgs))
        if len(calls) == 1:
            raise RuntimeError("model crashed")
        return [{"ok": True}] * len(imgs)

    b = MicroBatcher(run, max_batch=4, max_wait_ms=1, queue_size=10)
    b.start()
    with pytest.raises(RuntimeError):
        await b.submit(object())
    assert await b.submit(object()) == {"ok": True}
    await b.stop()


# ── Service ───────────────────────────────────────────────────
async def test_safe_image_is_decided_locally_then_served_from_cache(make_service, models):
    svc = make_service()
    await svc.start()
    first = await svc.moderate(png((10, 10, 10)))
    second = await svc.moderate(png((10, 10, 10)))
    await svc.stop()
    assert (first["decision"], first["source"]) == ("safe", "local")
    assert (second["decision"], second["source"]) == ("safe", "cache")
    assert models[0].calls == 1


async def test_duplicates_in_flight_share_one_model_run(make_service, models):
    svc = make_service()
    await svc.start()
    results = await asyncio.gather(*[svc.moderate(png((200, 10, 10))) for _ in range(6)])
    await svc.stop()
    assert {r["decision"] for r in results} == {"block"}
    assert sum(models[0].batch_sizes) == 1
    assert sorted(r["source"] for r in results).count("coalesced") == 5


async def test_different_images_are_scored_in_shared_batches(make_service, models):
    svc = make_service()
    await svc.start()
    await asyncio.gather(*[svc.moderate(png((i, 10, 10))) for i in range(16)])
    await svc.stop()
    assert max(models[0].batch_sizes) > 1
    assert sum(models[0].batch_sizes) == 16


async def test_uncertain_results_are_not_cached_while_a_second_opinion_exists(make_service, models):
    class Down:
        async def classify(self, data, mime):
            from app.escalation import EscalationError
            raise EscalationError("offline")
    svc = make_service(escalator=Down())
    await svc.start()
    a = await svc.moderate(png((90, 10, 10)))   # nudity 0.35: between thresholds
    b = await svc.moderate(png((90, 10, 10)))
    await svc.stop()
    assert a["decision"] == b["decision"] == "uncertain"
    assert b["source"] == "local" and models[0].calls == 2


async def test_uncertain_results_are_cached_when_there_is_no_second_opinion(make_service, models):
    svc = make_service()
    await svc.start()
    await svc.moderate(png((90, 10, 10)))
    b = await svc.moderate(png((90, 10, 10)))
    await svc.stop()
    assert b["decision"] == "uncertain" and b["source"] == "cache" and models[0].calls == 1


async def test_without_violence_model_nothing_is_called_safe_locally(make_service):
    svc = make_service(violence=False)
    await svc.start()
    r = await svc.moderate(png((10, 10, 10)))
    await svc.stop()
    assert r["decision"] == "uncertain" and r["scores"]["violence"] is None


async def test_unreadable_image_is_rejected(make_service):
    svc = make_service()
    await svc.start()
    with pytest.raises(InvalidImage):
        await svc.moderate(b"definitely not an image")
    await svc.stop()


async def test_overload_is_reported(make_service, settings):
    from dataclasses import replace
    svc = make_service(s=replace(settings, queue_size=1, max_batch=1, max_wait_ms=0))
    # worker not started → the queue fills up
    first = asyncio.ensure_future(svc.moderate(png((1, 1, 1))))
    await asyncio.sleep(0.01)
    with pytest.raises(Overloaded):
        await svc.moderate(png((2, 2, 2)))
    first.cancel()
