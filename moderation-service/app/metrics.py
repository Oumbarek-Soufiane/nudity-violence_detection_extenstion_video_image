"""Prometheus metrics (for Grafana/alerting) and a rolling window for the live dashboard."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import Optional

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

LATENCY_BUCKETS = (0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10)


class Metrics:
    def __init__(self, registry: Optional[CollectorRegistry] = None):
        self.registry = registry or CollectorRegistry()
        r = self.registry
        self.requests = Counter("moderation_requests_total", "Moderation requests", ["source", "decision"], registry=r)
        self.latency = Histogram("moderation_request_seconds", "End-to-end latency", ["source"],
                                 buckets=LATENCY_BUCKETS, registry=r)
        self.errors = Counter("moderation_errors_total", "Failed requests", ["reason"], registry=r)
        self.escalations = Counter("moderation_escalations_total", "Calls to the paid API", ["outcome"], registry=r)
        self.batch_size = Histogram("moderation_batch_size", "Images per model run",
                                    buckets=(1, 2, 4, 8, 16, 32, 64), registry=r)
        self.queue_wait = Histogram("moderation_queue_wait_seconds", "Time the oldest image waited for its batch",
                                    buckets=LATENCY_BUCKETS, registry=r)
        self.inference = Histogram("moderation_inference_seconds", "Model time per batch",
                                   buckets=LATENCY_BUCKETS, registry=r)
        self.queue_depth = Gauge("moderation_queue_depth", "Images waiting for a model run", registry=r)
        self.window = Window()

    def observe_request(self, source: str, decision: str, seconds: float) -> None:
        self.requests.labels(source, decision).inc()
        self.latency.labels(source).observe(seconds)
        self.window.add(source, decision, seconds, ok=True)

    def observe_error(self, reason: str, seconds: float) -> None:
        self.errors.labels(reason).inc()
        self.window.add("error", "error", seconds, ok=False)

    def observe_batch(self, size: int, waited: float, inference: float) -> None:
        self.batch_size.observe(size)
        self.queue_wait.observe(waited)
        self.inference.observe(inference)
        self.window.batches.append(size)


@dataclass
class _Event:
    at: float
    source: str
    decision: str
    seconds: float
    ok: bool


class Window:
    """Last N requests, summarised for the dashboard (Prometheus remains the source of truth)."""

    def __init__(self, size: int = 2000):
        self.events: deque[_Event] = deque(maxlen=size)
        self.batches: deque[int] = deque(maxlen=500)
        self.started = time.time()
        self.totals = {"requests": 0, "paid_calls_avoided": 0, "paid_calls": 0}

    def add(self, source: str, decision: str, seconds: float, ok: bool) -> None:
        self.events.append(_Event(time.time(), source, decision, seconds, ok))
        self.totals["requests"] += 1
        if ok and source in ("cache", "local", "coalesced"):
            self.totals["paid_calls_avoided"] += 1
        if source == "escalated":
            self.totals["paid_calls"] += 1

    def summary(self, queue_depth: int) -> dict:
        ev = list(self.events)
        n = len(ev)
        lat = sorted(e.seconds for e in ev if e.ok)

        def pct(p: float) -> Optional[float]:
            return round(lat[min(len(lat) - 1, int(p * len(lat)))] * 1000, 1) if lat else None

        def share(pred) -> Optional[float]:
            return round(sum(1 for e in ev if pred(e)) / n, 4) if n else None

        recent = [e for e in ev if e.at >= time.time() - 60]
        return {
            "window_requests": n,
            "requests_per_s_last_minute": round(len(recent) / 60, 2),
            "latency_ms": {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99)},
            "share": {
                "cache": share(lambda e: e.source in ("cache", "coalesced")),
                "local": share(lambda e: e.source == "local"),
                "escalated": share(lambda e: e.source == "escalated"),
                "uncertain_unresolved": share(lambda e: e.ok and e.decision == "uncertain"),
                "errors": share(lambda e: not e.ok),
            },
            "decisions": {d: sum(1 for e in ev if e.decision == d) for d in ("safe", "block", "uncertain")},
            "avg_batch_size": round(sum(self.batches) / len(self.batches), 2) if self.batches else None,
            "queue_depth": queue_depth,
            "totals": dict(self.totals),
            "uptime_s": round(time.time() - self.started),
            "series": [{"t": round(e.at, 2), "ms": round(e.seconds * 1000, 1), "source": e.source} for e in ev[-300:]],
        }
