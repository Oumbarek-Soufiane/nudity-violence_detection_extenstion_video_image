"""Load benchmark for a running moderation service.

  python bench/benchmark.py --url http://localhost:8000 --name batched --repeats 1 --out results/batched.json

Images: real everyday photos from picsum.photos (Unsplash) when reachable, cached in
bench/images/; otherwise generated test images (flagged in the results).
Each unique image is sent `--repeats` times in shuffled order, so repeats > 1 shows
what the cache does on pages where the same images come back (logos, avatars, ads).
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import random
import statistics
import time

import httpx
import numpy as np
from PIL import Image

HERE = os.path.dirname(__file__)


def synthetic(i: int) -> bytes:
    rng = np.random.default_rng(i)
    h, w = 480, 640
    y, x = np.mgrid[0:h, 0:w]
    base = rng.integers(0, 255, 3)
    img = (base + 60 * np.sin(x / rng.integers(20, 90))[..., None] + 60 * np.cos(y / rng.integers(20, 90))[..., None])
    img += rng.normal(0, 12, (h, w, 3))
    buf = io.BytesIO()
    Image.fromarray(np.clip(img, 0, 255).astype(np.uint8)).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def load_images(n: int) -> tuple[list[bytes], str]:
    """Real photos from picsum.photos: ask its list API for valid ids (ids have gaps), then download."""
    folder = os.path.join(HERE, "images")
    os.makedirs(folder, exist_ok=True)
    images: list[bytes] = []
    try:
        with httpx.Client(timeout=20, follow_redirects=True) as client:
            ids: list[str] = []
            page = 1
            while len(ids) < n and page <= 10:
                r = client.get("https://picsum.photos/v2/list", params={"page": page, "limit": 100})
                r.raise_for_status()
                ids += [item["id"] for item in r.json()]
                page += 1
            for pid in ids:
                if len(images) == n:
                    break
                path = os.path.join(folder, f"{pid}.jpg")
                if not os.path.exists(path):
                    r = client.get(f"https://picsum.photos/id/{pid}/640/480")
                    if r.status_code != 200:
                        continue
                    open(path, "wb").write(r.content)
                images.append(open(path, "rb").read())
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        print(f"picsum.photos unavailable ({exc}); using generated images")
    if len(images) < n:
        missing = n - len(images)
        label = "picsum.photos (Unsplash everyday photos, 640×480)" if not missing else \
            f"{len(images)} picsum.photos photos + {missing} generated images"
        return images + [synthetic(k) for k in range(missing)], label
    return images, "picsum.photos (Unsplash everyday photos, 640×480)"


async def run(url: str, images: list[bytes], repeats: int, concurrency: int) -> dict:
    jobs = [img for img in images for _ in range(repeats)]
    random.Random(42).shuffle(jobs)
    sem = asyncio.Semaphore(concurrency)
    lat, sources, decisions, errors = [], {}, {}, {}

    async with httpx.AsyncClient(base_url=url, timeout=60,
                                 limits=httpx.Limits(max_connections=concurrency)) as client:
        # warm-up so model loading / first-run costs are not counted
        await client.post("/v1/moderate/file", files={"file": ("w.jpg", synthetic(99999), "image/jpeg")})

        async def one(data: bytes):
            async with sem:
                t = time.perf_counter()
                try:
                    r = await client.post("/v1/moderate/file", files={"file": ("i.jpg", data, "image/jpeg")})
                except httpx.HTTPError as exc:
                    errors[type(exc).__name__] = errors.get(type(exc).__name__, 0) + 1
                    return
                dt = time.perf_counter() - t
                if r.status_code != 200:
                    errors[str(r.status_code)] = errors.get(str(r.status_code), 0) + 1
                    return
                body = r.json()
                lat.append(dt)
                sources[body["source"]] = sources.get(body["source"], 0) + 1
                decisions[body["decision"]] = decisions.get(body["decision"], 0) + 1

        started = time.perf_counter()
        await asyncio.gather(*[one(j) for j in jobs])
        wall = time.perf_counter() - started
        stats = (await client.get("/stats")).json()

    lat.sort()
    q = lambda p: round(lat[min(len(lat) - 1, int(p * len(lat)))] * 1000, 1) if lat else None
    ok = len(lat)
    answered_free = sum(v for k, v in sources.items() if k in ("cache", "coalesced", "local")) - decisions.get("uncertain", 0)
    return {
        "requests": len(jobs), "ok": ok, "errors": errors,
        "seconds": round(wall, 2),
        "throughput_img_s": round(ok / wall, 1) if wall else None,
        "latency_ms": {"p50": q(0.50), "p95": q(0.95), "p99": q(0.99),
                       "mean": round(statistics.mean(lat) * 1000, 1) if lat else None},
        "sources": sources, "decisions": decisions,
        "share_cache": round((sources.get("cache", 0) + sources.get("coalesced", 0)) / ok, 4) if ok else None,
        "share_decided_without_paid_api": round(answered_free / ok, 4) if ok else None,
        "share_needing_paid_api": round(decisions.get("uncertain", 0) / ok, 4) if ok else None,
        "avg_batch_size": stats.get("avg_batch_size"),
        "service_config": stats.get("config"),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--name", required=True)
    ap.add_argument("--images", type=int, default=200)
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    images, source = load_images(a.images)
    result = asyncio.run(run(a.url, images, a.repeats, a.concurrency))
    result.update({"scenario": a.name, "unique_images": len(images), "repeats": a.repeats,
                   "concurrency": a.concurrency, "image_source": source,
                   "cpu_count": os.cpu_count()})
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    json.dump(result, open(a.out, "w"), indent=2)
    print(json.dumps({k: result[k] for k in ("scenario", "throughput_img_s", "latency_ms", "share_cache",
                                             "share_decided_without_paid_api", "avg_batch_size", "errors")}))


if __name__ == "__main__":
    main()
