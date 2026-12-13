"""Image models. Each model scores a batch of RGB images in one call."""
from __future__ import annotations

from typing import Protocol, Sequence

from PIL import Image


class BatchModel(Protocol):
    name: str

    def score(self, images: Sequence[Image.Image]) -> list[float]:
        """Return one score in [0, 1] per image (higher = more likely unsafe)."""
        ...
