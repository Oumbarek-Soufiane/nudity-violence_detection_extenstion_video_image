"""The real models' maths and plumbing. CLIP tests run when its files are present (CI)."""
import os

import numpy as np
import pytest
from PIL import Image

from app.models import nudity, violence


def photo(seed=0, size=(640, 480)):
    rng = np.random.default_rng(seed)
    return Image.fromarray(rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8))


def test_nudity_preprocess_pads_to_square_and_scales():
    arr = nudity.preprocess(Image.new("RGB", (200, 100), (255, 255, 255)))
    assert arr.shape == (3, 320, 320)
    assert arr[:, 10, 10].tolist() == [1.0, 1.0, 1.0]     # image area (top)
    assert arr[:, 300, 10].tolist() == [0.0, 0.0, 0.0]    # black padding (bottom)


def test_explicit_score_ignores_covered_and_face_classes():
    out = np.zeros((2, 4 + len(nudity.LABELS), 5), dtype=np.float32)
    out[0, 4 + nudity.LABELS.index("FACE_FEMALE"), 0] = 0.99
    out[0, 4 + nudity.LABELS.index("BELLY_COVERED"), 1] = 0.95
    out[1, 4 + nudity.LABELS.index("FEMALE_BREAST_EXPOSED"), 3] = 0.81
    assert nudity.explicit_scores(out).round(2).tolist() == [0.0, 0.81]


def test_real_nudity_model_scores_a_batch_and_plain_images_are_clean():
    model = nudity.NudityModel()
    images = [photo(i) for i in range(3)] + [Image.new("RGB", (300, 200), (40, 120, 200))]
    scores = model.score(images)
    assert len(scores) == 4
    assert all(0.0 <= s < 0.25 for s in scores)
    assert model.score([]) == []


def test_batched_and_single_scores_match():
    model = nudity.NudityModel()
    images = [photo(i) for i in range(4)]
    batched = model.score(images)
    single = [model.score([im])[0] for im in images]
    assert np.allclose(batched, single, atol=1e-4)


def test_clip_preprocess_centre_crops_to_224():
    arr = violence.preprocess(Image.new("RGB", (640, 360), (255, 0, 0)))
    assert arr.shape == (3, 224, 224)
    expected_red = (1.0 - violence.MEAN[0]) / violence.STD[0]
    assert abs(arr[0, 112, 112] - expected_red) < 1e-4


def test_violence_probability_sums_the_violent_prompts():
    text = np.eye(4, dtype=np.float32)                    # 4 prompts, first 2 violent
    violent = np.array([True, True, False, False])
    near_violent = np.array([[1, 0, 0, 0]], dtype=np.float32)
    near_safe = np.array([[0, 0, 0.6, 0.8]], dtype=np.float32)
    assert violence.violence_probability(near_violent, text, violent)[0] > 0.99
    assert violence.violence_probability(near_safe, text, violent)[0] < 0.01


CLIP_DIR = os.environ.get("MODEL_DIR", "/models")
needs_clip = pytest.mark.skipif(not os.path.exists(os.path.join(CLIP_DIR, "clip", "prompts.npz")),
                                reason="CLIP model files not downloaded")


@needs_clip
def test_real_clip_model_scores_a_batch():
    model = violence.ViolenceModel(CLIP_DIR)
    scores = model.score([photo(1), Image.new("RGB", (300, 300), (20, 160, 60))])
    assert len(scores) == 2 and all(0.0 <= s <= 1.0 for s in scores)
    # the quantised model scales activations per batch, so batch-mates shift scores slightly
    assert abs(model.score([photo(1)])[0] - scores[0]) < 0.02
