"""Nudity detection with NudeNet's 320n ONNX detector (MIT), run in batches.

The detector predicts body-part classes; an image's nudity score is the highest
confidence of any *explicit* class anywhere in the image.
"""
from __future__ import annotations

import os
from typing import Sequence

import numpy as np
import onnxruntime as ort
from PIL import Image

LABELS = [
    "FEMALE_GENITALIA_COVERED", "FACE_FEMALE", "BUTTOCKS_EXPOSED", "FEMALE_BREAST_EXPOSED",
    "FEMALE_GENITALIA_EXPOSED", "MALE_BREAST_EXPOSED", "ANUS_EXPOSED", "FEET_EXPOSED",
    "BELLY_COVERED", "FEET_COVERED", "ARMPITS_COVERED", "ARMPITS_EXPOSED", "FACE_MALE",
    "BELLY_EXPOSED", "MALE_GENITALIA_EXPOSED", "ANUS_COVERED", "FEMALE_BREAST_COVERED",
    "BUTTOCKS_COVERED",
]
EXPLICIT = ["BUTTOCKS_EXPOSED", "FEMALE_BREAST_EXPOSED", "FEMALE_GENITALIA_EXPOSED",
            "ANUS_EXPOSED", "MALE_GENITALIA_EXPOSED"]
EXPLICIT_IDX = np.array([LABELS.index(c) for c in EXPLICIT])
SIZE = 320


def default_model_path() -> str:
    """The nudenet package ships 320n.onnx. Find it without importing nudenet (which needs OpenCV)."""
    import importlib.util
    spec = importlib.util.find_spec("nudenet")
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError("Install the model with: pip install --no-deps nudenet")
    return os.path.join(list(spec.submodule_search_locations)[0], "320n.onnx")


def preprocess(img: Image.Image, size: int = SIZE) -> np.ndarray:
    """Pad to a square at the top-left (as NudeNet does), resize, scale to 0..1, CHW."""
    img = img.convert("RGB")
    side = max(img.size)
    canvas = Image.new("RGB", (side, side), (0, 0, 0))
    canvas.paste(img, (0, 0))
    arr = np.asarray(canvas.resize((size, size), Image.BILINEAR), dtype=np.float32) / 255.0
    return arr.transpose(2, 0, 1)


def explicit_scores(output: np.ndarray) -> np.ndarray:
    """output: (batch, 4 + classes, anchors) → max explicit-class confidence per image."""
    class_scores = output[:, 4:, :]                      # (batch, classes, anchors)
    return class_scores[:, EXPLICIT_IDX, :].max(axis=(1, 2)).astype(float)


class NudityModel:
    name = "nudity"

    def __init__(self, model_path: str | None = None, threads: int = 0):
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(model_path or default_model_path(), opts,
                                            providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name

    def score(self, images: Sequence[Image.Image]) -> list[float]:
        if not images:
            return []
        batch = np.stack([preprocess(im) for im in images])
        (output,) = self.session.run(None, {self.input_name: batch})
        return [float(np.clip(s, 0.0, 1.0)) for s in explicit_scores(output)]
