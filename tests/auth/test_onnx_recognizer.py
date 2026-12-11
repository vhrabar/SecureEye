"""Tests for the SFace recognizer wrapper, against a faked ``cv2.FaceRecognizerSF``."""

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

# Path setup
SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth.interfaces import Face, Recognizer  # noqa: E402
from auth.onnx import sface  # noqa: E402
from auth.onnx.sface import SFACE_DIM, SFACE_MODEL_ID, SFaceRecognizer  # noqa: E402

SFACE_MODEL = Path(SRC_DIR) / "onnx-models" / "face_recognition_sface_2021dec.onnx"

# right eye, left eye, nose tip, right mouth, left mouth
LANDMARKS = np.array([[140, 110], [190, 110], [165, 140], [145, 170], [185, 170]], dtype=np.float32)
FACE = Face((100, 60, 120, 140), LANDMARKS, score=0.95)


class FakeSFace:
    """Records what the wrapper asks of ``cv2.FaceRecognizerSF``."""

    def __init__(self, args):
        self.create_args = args
        self.aligned_inputs = []
        self.output = np.arange(1, SFACE_DIM + 1, dtype=np.float32).reshape(1, -1)

    def alignCrop(self, image, row):  # noqa: N802 - OpenCV's name
        self.aligned_inputs.append((image.shape, np.array(row)))
        return np.zeros((112, 112, 3), dtype=np.uint8)

    def feature(self, aligned):
        return self.output


@pytest.fixture
def fake_model(monkeypatch):
    holder = {}

    def create(*args):
        holder["model"] = FakeSFace(args)
        return holder["model"]

    monkeypatch.setattr(sface.cv2.FaceRecognizerSF, "create", staticmethod(create))
    recognizer = SFaceRecognizer("/models/sface.onnx")
    return recognizer, holder["model"]


def test_is_a_similarity_recognizer(fake_model):
    recognizer, _ = fake_model

    assert isinstance(recognizer, Recognizer)
    assert recognizer.model_id == SFACE_MODEL_ID
    assert recognizer.dim == SFACE_DIM
    assert recognizer.metric == "similarity"


def test_create_receives_the_model_path(fake_model):
    _, model = fake_model

    assert model.create_args == ("/models/sface.onnx", "")


def test_model_id_can_come_from_config(monkeypatch):
    monkeypatch.setattr(
        sface.cv2.FaceRecognizerSF, "create", staticmethod(lambda *args: FakeSFace(args))
    )

    assert SFaceRecognizer("/m.onnx", model_id="custom").model_id == "custom"


def test_embed_aligns_on_the_yunet_row(fake_model):
    recognizer, model = fake_model

    recognizer.embed(np.zeros((240, 320, 3), dtype=np.uint8), FACE)

    shape, row = model.aligned_inputs[0]
    assert shape == (240, 320, 3)
    assert row.shape == (1, 15)
    np.testing.assert_array_equal(row[0, 4:14], LANDMARKS.ravel())


def test_embed_converts_grayscale_to_bgr(fake_model):
    recognizer, model = fake_model

    recognizer.embed(np.zeros((240, 320), dtype=np.uint8), FACE)

    assert model.aligned_inputs[0][0] == (240, 320, 3)


def test_embed_returns_a_normalized_tagged_embedding(fake_model):
    recognizer, _ = fake_model

    embedding = recognizer.embed(np.zeros((240, 320, 3), dtype=np.uint8), FACE)

    assert embedding.model_id == SFACE_MODEL_ID
    assert embedding.dim == SFACE_DIM
    assert np.linalg.norm(embedding.vector) == pytest.approx(1.0)


def test_embed_refuses_a_face_without_yunet_landmarks(fake_model):
    recognizer, _ = fake_model

    with pytest.raises(ValueError, match="landmarks"):
        recognizer.embed(np.zeros((240, 320, 3), dtype=np.uint8), Face((0, 0, 10, 10)))


def test_embed_refuses_a_feature_of_the_wrong_length(fake_model):
    recognizer, model = fake_model
    model.output = np.ones((1, 64), dtype=np.float32)

    with pytest.raises(ValueError, match="64"):
        recognizer.embed(np.zeros((240, 320, 3), dtype=np.uint8), FACE)


def test_opencv_still_ships_face_recognizer_sf():
    """The fake must not drift from the OpenCV build we ship against."""
    assert hasattr(cv2, "FaceRecognizerSF")
    assert hasattr(cv2.FaceRecognizerSF, "create")


@pytest.fixture(scope="module")
def real_recognizer():
    return SFaceRecognizer(SFACE_MODEL)


@pytest.mark.skipif(not SFACE_MODEL.exists(), reason="SFace model not fetched")
class TestRealModel:
    @pytest.fixture
    def recognizer(self, real_recognizer):
        return real_recognizer

    @staticmethod
    def _image(seed):
        return np.random.default_rng(seed).integers(0, 256, (240, 320, 3), dtype=np.uint8)

    def test_embedding_is_128_values_of_unit_length(self, recognizer):
        embedding = recognizer.embed(self._image(0), FACE)

        assert embedding.vector.shape == (SFACE_DIM,)
        assert np.linalg.norm(embedding.vector) == pytest.approx(1.0, abs=1e-5)

    def test_same_input_gives_the_same_embedding(self, recognizer):
        first = recognizer.embed(self._image(0), FACE)
        second = recognizer.embed(self._image(0), FACE)

        assert first.cosine(second) == pytest.approx(1.0, abs=1e-5)

    def test_different_inputs_score_lower_than_identical_ones(self, recognizer):
        base = recognizer.embed(self._image(0), FACE)
        other = recognizer.embed(self._image(1), FACE)

        assert base.cosine(other) < base.cosine(base)
