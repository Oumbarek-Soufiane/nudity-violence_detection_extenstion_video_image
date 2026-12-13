"""Service settings, read once from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def _int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _bool(name: str, default: bool) -> bool:
    return _env(name, "1" if default else "0").lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Batching: wait up to MAX_WAIT_MS to collect up to MAX_BATCH images per model run.
    max_batch: int = field(default_factory=lambda: _int("MAX_BATCH", 16))
    max_wait_ms: float = field(default_factory=lambda: _float("MAX_WAIT_MS", 8.0))
    # Back-pressure: requests beyond this many waiting images get 503 + Retry-After.
    queue_size: int = field(default_factory=lambda: _int("QUEUE_SIZE", 256))
    inference_threads: int = field(default_factory=lambda: _int("INFERENCE_THREADS", 0))  # 0 = onnxruntime default

    # Cache: Redis when REDIS_URL is set, otherwise an in-process LRU.
    cache_enabled: bool = field(default_factory=lambda: _bool("CACHE_ENABLED", True))
    redis_url: str = field(default_factory=lambda: _env("REDIS_URL", ""))
    cache_ttl_s: int = field(default_factory=lambda: _int("CACHE_TTL_S", 7 * 24 * 3600))
    memory_cache_items: int = field(default_factory=lambda: _int("MEMORY_CACHE_ITEMS", 10_000))

    # Models
    model_dir: str = field(default_factory=lambda: _env("MODEL_DIR", "/models"))
    violence_model: str = field(default_factory=lambda: _env("VIOLENCE_MODEL", "clip"))  # clip | none

    # Policy thresholds (scores are 0..1)
    nudity_block: float = field(default_factory=lambda: _float("NUDITY_BLOCK", 0.50))
    nudity_safe: float = field(default_factory=lambda: _float("NUDITY_SAFE", 0.25))
    violence_block: float = field(default_factory=lambda: _float("VIOLENCE_BLOCK", 0.60))
    violence_safe: float = field(default_factory=lambda: _float("VIOLENCE_SAFE", 0.25))

    # Escalation of uncertain images to Gemini (optional, paid)
    gemini_api_key: str = field(default_factory=lambda: _env("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: _env("GEMINI_MODEL", "gemini-3-flash-preview"))
    escalation_timeout_s: float = field(default_factory=lambda: _float("ESCALATION_TIMEOUT_S", 20.0))

    # Input limits
    max_image_bytes: int = field(default_factory=lambda: _int("MAX_IMAGE_BYTES", 10 * 1024 * 1024))
    fetch_timeout_s: float = field(default_factory=lambda: _float("FETCH_TIMEOUT_S", 8.0))
    allow_private_urls: bool = field(default_factory=lambda: _bool("ALLOW_PRIVATE_URLS", False))

    @property
    def model_version(self) -> str:
        """Part of every cache key, so changing models or thresholds never serves stale verdicts."""
        return (f"nudenet320n+{self.violence_model}"
                f"|n{self.nudity_block}/{self.nudity_safe}|v{self.violence_block}/{self.violence_safe}")
