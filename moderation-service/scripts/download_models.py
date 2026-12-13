"""Download CLIP ViT-B/32 (ONNX export by Xenova, MIT) and precompute the prompt embeddings.

Run at image build time (Docker) or in CI:  python scripts/download_models.py /models
Writes:
  /models/clip/vision_model.onnx   image encoder used at runtime
  /models/clip/prompts.npz         normalised text embeddings of the prompts in app/models/violence.py
The text encoder and tokenizer are only needed here, never at runtime.
"""
from __future__ import annotations

import os
import sys
import urllib.request

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.models.violence import SAFE_PROMPTS, VIOLENT_PROMPTS  # noqa: E402

REPO = os.environ.get("CLIP_REPO", "Xenova/clip-vit-base-patch32")
VARIANT = os.environ.get("CLIP_VARIANT", "_quantized")  # "" for full precision
BASE = f"https://huggingface.co/{REPO}/resolve/main"


def download(url: str, dest: str) -> None:
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return
    tmp = dest + ".part"
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
    os.replace(tmp, dest)


def main(model_dir: str) -> None:
    import onnxruntime as ort
    from tokenizers import Tokenizer

    out = os.path.join(model_dir, "clip")
    os.makedirs(out, exist_ok=True)
    vision = os.path.join(out, "vision_model.onnx")
    text = os.path.join(out, "text_model.onnx")
    tok = os.path.join(out, "tokenizer.json")
    download(f"{BASE}/onnx/vision_model{VARIANT}.onnx", vision)
    download(f"{BASE}/onnx/text_model{VARIANT}.onnx", text)
    download(f"{BASE}/tokenizer.json", tok)

    tokenizer = Tokenizer.from_file(tok)
    tokenizer.no_padding()
    session = ort.InferenceSession(text, providers=["CPUExecutionProvider"])
    inputs = {i.name for i in session.get_inputs()}
    outputs = [o.name for o in session.get_outputs()]
    out_name = "text_embeds" if "text_embeds" in outputs else outputs[0]

    prompts = VIOLENT_PROMPTS + SAFE_PROMPTS
    embeds = []
    for p in prompts:
        ids = np.array([tokenizer.encode(p).ids], dtype=np.int64)
        feed = {"input_ids": ids}
        if "attention_mask" in inputs:
            feed["attention_mask"] = np.ones_like(ids)
        (e,) = session.run([out_name], feed)
        embeds.append(e[0])
    embeds = np.array(embeds, dtype=np.float32)
    embeds /= np.linalg.norm(embeds, axis=1, keepdims=True)
    violent = np.array([True] * len(VIOLENT_PROMPTS) + [False] * len(SAFE_PROMPTS))
    np.savez(os.path.join(out, "prompts.npz"), embeds=embeds, violent=violent, prompts=np.array(prompts))
    os.remove(text)  # not needed at runtime
    print(f"ok: {len(prompts)} prompts, embedding size {embeds.shape[1]}, vision model {os.path.getsize(vision)//2**20} MB")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/models")
