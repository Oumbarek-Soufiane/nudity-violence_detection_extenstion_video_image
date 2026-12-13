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

RESULTS_PLACEHOLDER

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
