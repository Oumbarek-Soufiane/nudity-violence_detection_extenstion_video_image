# SafeSurf Moderation Service

[![Moderation service](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/moderation-service.yml/badge.svg)](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/workflows/moderation-service.yml)

The AI back end of SafeSurf Kids, rebuilt as a production-style inference service.
The first version sent **every** image to a paid multimodal API. This service answers
most images itself, with open-source models running on CPU, and only asks the paid
API about images its own models are unsure of.

```
                     ┌──────────── cache hit (SHA-256 of the image) ─────────────┐
 image ─► /v1/moderate ─► cache ─► coalesce duplicates ─► queue ─► micro-batch ─► NudeNet + CLIP ─► policy
                                                         (bounded:            (≤16 images     │
                                                          503 when full)       or 8 ms)        ├─ sure: safe / block
                                                                                               └─ unsure: Gemini (optional)
```

## What it does

| Piece | How | Why |
|---|---|---|
| **Local models** | [NudeNet](https://github.com/notAI-tech/NudeNet) 320n detector (MIT) for nudity; [CLIP ViT-B/32](https://huggingface.co/Xenova/clip-vit-base-patch32) zero-shot for violence, both ONNX on CPU | No per-image fee, no data sent to a third party, predictable latency |
| **Confidence policy** | Block above a high threshold, allow below a low one, escalate in between | The paid API only sees the hard cases |
| **Escalation** | Gemini with the original SafeSurf prompt; if it is down or not configured, the image stays blurred | Fails closed — the right default for a children’s product |
| **Cache** | SHA-256 of the image bytes + model version → verdict, in Redis (shared by replicas) or an in-process LRU | Logos, avatars and ads repeat across pages; each is analysed once |
| **Request coalescing** | Identical images in flight share one analysis | No duplicate work when a page loads the same image 10× |
| **Dynamic micro-batching** | Requests wait up to 8 ms to share a model run of up to 16 images | Better hardware use under load |
| **Back-pressure** | Bounded queue; when full the API answers 503 + `Retry-After`, and `/readyz` fails so Kubernetes routes traffic elsewhere | Latency stays bounded instead of growing without limit |
| **Safe URL fetching** | http/https only, public IPs only (checked again on every redirect), 10 MB cap, timeouts | Blocks SSRF (e.g. cloud metadata at 169.254.169.254) |
| **Input limits** | Size limit, decompression-bomb guard, decoding off the event loop | One bad image cannot stall the service |
| **Observability** | Prometheus `/metrics` (latency by source, batch size, queue wait, escalations, errors) and a live `/dashboard` | You can see where time and money go |

## Results

Measured by the CI pipeline on every change: the real Docker image, 200 everyday photos,
16 concurrent clients, on a standard GitHub Actions runner (4 vCPU, no GPU).

| Set-up | Requests | Throughput | Median latency | p95 latency | Images per model run | From cache | Decided without paid API |
|---|---|---|---|---|---|---|---|
| One image per model run, no cache (baseline) | 200 | 6.8 img/s | 2.32 s | 2.57 s | 1.0 | 0% | 84% |
| Dynamic micro-batching | 200 | **13.3 img/s (2.0×)** | **1.17 s** | 1.47 s | 7.4 | 0% | 82% |
| Micro-batching + cache, each image seen 3 times | 600 | **39.0 img/s (5.7×)** | **33 ms** | 1.15 s | 6.9 | 67% | 84% |

*Run [49128336351](https://github.com/Oumbarek-Soufiane/nudity-violence_detection_extenstion_video_image/actions/runs/49128336351): 200 photos from picsum.photos (Unsplash), 16 concurrent clients, 4 vCPU, no GPU. Latency is under full load, so it includes time waiting in the queue.*

**What the numbers say**

- **Batching doubles throughput on the same CPU** and halves latency under load: the models do more useful work per run.
- **The cache turns repeat images into ~30 ms answers.** On pages where logos, avatars and thumbnails come back, two out of three requests never reach a model.
- **82–84% of everyday photos are decided locally,** with no paid API call. Without this service, every one of them was a Gemini request.
- **Weak spot: 2–4 of the 200 everyday photos (1–2%) were blocked by mistake.** The thresholds are untuned starting points; the next step is tuning them, or sending borderline violence scores to the second opinion instead of blocking.

## API

```bash
# upload a file
curl -F file=@photo.jpg http://localhost:8000/v1/moderate/file
# or JSON: base64 or a public URL
curl -H 'content-type: application/json' -d '{"image_url":"https://example.com/a.jpg"}' http://localhost:8000/v1/moderate
```
```json
{"decision": "safe", "category": "safe", "reason": "No nudity or violence detected",
 "scores": {"nudity": 0.004, "violence": 0.08}, "source": "local", "latency_ms": 41.3,
 "model_version": "nudenet320n+clip|n0.5/0.25|v0.6/0.25"}
```
`decision` is `safe`, `block` or `uncertain` (keep blurred). `source` says who answered:
`cache`, `coalesced`, `local` or `escalated`.

| Endpoint | |
|---|---|
| `POST /v1/moderate/file` | multipart upload |
| `POST /v1/moderate` | `{"image_base64": …}` or `{"image_url": …}` |
| `GET /dashboard` | live dashboard |
| `GET /metrics` | Prometheus metrics |
| `GET /stats` | dashboard data as JSON |
| `GET /healthz`, `GET /readyz` | liveness, readiness (fails while the queue is full) |

## Run it

```bash
docker compose up --build              # service + Redis → http://localhost:8000/dashboard
GEMINI_API_KEY=… docker compose up     # with escalation of uncertain images
kubectl apply -f k8s/moderation.yaml   # 2–8 replicas (CPU autoscaling), shared Redis cache
```

Settings (environment variables): `MAX_BATCH`, `MAX_WAIT_MS`, `QUEUE_SIZE`, `REDIS_URL`,
`CACHE_ENABLED`, `VIOLENCE_MODEL` (`clip`/`none`), `NUDITY_BLOCK`, `NUDITY_SAFE`,
`VIOLENCE_BLOCK`, `VIOLENCE_SAFE`, `GEMINI_API_KEY`, `GEMINI_MODEL`. See `app/config.py`.

## Tests

```bash
pip install -r requirements-dev.txt tokenizers && pip install --no-deps nudenet
python scripts/download_models.py ./models
MODEL_DIR=./models python -m pytest -q
```
55 tests: decision policy, cache expiry and eviction, Redis, request coalescing, batch
formation and back-pressure, a crashing batch not killing the worker, escalation and its
failure modes, SSRF (private IPs, IPv6 loopback, redirects to private hosts, non-http
schemes), size limits, metrics, and both real models (batched vs single-image scores).

## Limits, honestly

- **Accuracy is not measured here.** The benchmark uses everyday photos only, so it shows
  speed, cost and false blocks on normal content — not how well harmful content is caught.
  Measuring that needs a labelled dataset of harmful images, handled under proper safeguards.
- Thresholds are starting points; they should be tuned on labelled data.
- CLIP is quantised for CPU speed; its scores shift slightly with the other images in a batch.
- DNS is resolved twice when fetching a URL (check, then download), so a hostile DNS
  server could in theory answer differently the second time; pinning the checked IP would close that gap.
