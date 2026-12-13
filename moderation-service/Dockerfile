# ── Stage 1: download CLIP and precompute the prompt embeddings ──
FROM python:3.12-slim AS models
WORKDIR /build
COPY requirements.txt .
RUN pip install --no-cache-dir onnxruntime==1.22.0 numpy==2.2.1 pillow==11.1.0 tokenizers==0.21.0
COPY app/models app/models
COPY scripts scripts
RUN touch app/__init__.py && python scripts/download_models.py /models

# ── Stage 2: runtime ──
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MODEL_DIR=/models
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
 && pip install --no-cache-dir --no-deps nudenet==3.4.2   # only for its bundled 320n.onnx model
COPY --from=models /models /models
COPY app app
RUN useradd --system --uid 10001 app
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/healthz', timeout=2)"
# One process per container: the micro-batcher lives in-process; scale with replicas.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
