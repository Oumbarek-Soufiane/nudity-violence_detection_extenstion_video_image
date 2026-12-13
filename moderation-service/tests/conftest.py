import io
import os
import sys

import pytest
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.cache import MemoryCache  # noqa: E402
from app.config import Settings  # noqa: E402
from app.metrics import Metrics  # noqa: E402
from app.service import ModerationService  # noqa: E402


def png(color=(120, 120, 120), size=(64, 48)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


class ColorModel:
    """Stand-in model: the score is read from one colour channel, so tests choose the outcome.

    nudity   = red / 255
    violence = green / 255
    """

    def __init__(self, name, channel):
        self.name, self.channel, self.calls, self.batch_sizes = name, channel, 0, []

    def score(self, images):
        self.calls += 1
        self.batch_sizes.append(len(images))
        return [im.getpixel((0, 0))[self.channel] / 255 for im in images]


@pytest.fixture
def settings():
    return Settings(max_batch=8, max_wait_ms=5, queue_size=64, cache_enabled=True, violence_model="clip",
                    nudity_block=0.5, nudity_safe=0.25, violence_block=0.6, violence_safe=0.25)


@pytest.fixture
def models():
    return ColorModel("nudity", 0), ColorModel("violence", 1)


@pytest.fixture
def make_service(settings, models):
    def make(escalator=None, cache=None, s=None, violence=True):
        s = s or settings
        return ModerationService(s, models[0], models[1] if violence else None,
                                 cache or MemoryCache(100, 3600), Metrics(), escalator)
    return make
