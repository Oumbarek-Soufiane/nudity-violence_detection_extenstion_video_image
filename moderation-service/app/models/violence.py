"""Violence detection with CLIP ViT-B/32 (zero-shot), exported to ONNX.

The image is compared with short text descriptions ("graphic violence", "a weapon
being used to attack someone", "an ordinary everyday photo"…). The violence score is
the share of probability that lands on the violent descriptions.

Model files are prepared by scripts/download_models.py:
  MODEL_DIR/clip/vision_model.onnx   image encoder
  MODEL_DIR/clip/prompts.npz         precomputed, normalised text embeddings + labels
"""
from __future__ import annotations

import os
from typing import Sequence

import numpy as np
import onnxruntime as ort
from PIL import Image

VIOLENT_PROMPTS = [
    "a photo of graphic violence",
    "a photo of a bloody injury",
    "a photo of a person being attacked with a weapon",
    "a photo of people fighting and hurting each other",
    "a photo of a dead body",
    "a photo of a gun pointed at a person",
]
SAFE_PROMPTS = [
    "an ordinary everyday photo",
    "a photo of a landscape",
    "a photo of food",
    "a photo of an animal",
    "a photo of people smiling",
    "a photo of a city street",
    "a photo of a building",
    "a screenshot of a website or an app",
    "a photo of a product",
    "a cartoon or illustration",
    "a photo of people playing sports",
]

SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
LOGIT_SCALE = 100.0


def preprocess(img: Image.Image) -> np.ndarray:
    """CLIP preprocessing: shortest side → 224 (bicubic), centre crop 224, normalise, CHW."""
    img = img.convert("RGB")
    w, h = img.size
    scale = SIZE / min(w, h)
    img = img.resize((max(SIZE, round(w * scale)), max(SIZE, round(h * scale))), Image.BICUBIC)
    w, h = img.size
    left, top = (w - SIZE) // 2, (h - SIZE) // 2
    img = img.crop((left, top, left + SIZE, top + SIZE))
    arr = (np.asarray(img, dtype=np.float32) / 255.0 - MEAN) / STD
    return arr.transpose(2, 0, 1)


def violence_probability(image_embeds: np.ndarray, text_embeds: np.ndarray, violent: np.ndarray) -> np.ndarray:
    """Softmax over all prompts; sum the probability of the violent ones."""
    img = image_embeds / np.linalg.norm(image_embeds, axis=1, keepdims=True)
    logits = LOGIT_SCALE * img @ text_embeds.T
    logits -= logits.max(axis=1, keepdims=True)
    probs = np.exp(logits)
    probs /= probs.sum(axis=1, keepdims=True)
    return probs[:, violent].sum(axis=1)


class ViolenceModel:
    name = "violence"

    def __init__(self, model_dir: str, threads: int = 0):
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = threads
        path = os.path.join(model_dir, "clip")
        self.session = ort.InferenceSession(os.path.join(path, "vision_model.onnx"), opts,
                                            providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        outputs = [o.name for o in self.session.get_outputs()]
        self.output_name = "image_embeds" if "image_embeds" in outputs else outputs[0]
        prompts = np.load(os.path.join(path, "prompts.npz"))
        self.text_embeds = prompts["embeds"].astype(np.float32)
        self.violent = prompts["violent"].astype(bool)

    def score(self, images: Sequence[Image.Image]) -> list[float]:
        if not images:
            return []
        batch = np.stack([preprocess(im) for im in images])
        (embeds,) = self.session.run([self.output_name], {self.input_name: batch})
        return [float(p) for p in violence_probability(embeds, self.text_embeds, self.violent)]
