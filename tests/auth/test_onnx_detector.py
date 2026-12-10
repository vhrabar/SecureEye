"""Tests for the YuNet detector wrapper, against a faked ``cv2.FaceDetectorYN``."""

import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

# Path setup
SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth.interfaces import Detector, Face  # noqa: E402
from auth.onnx import yunet  # noqa: E402
from auth.onnx.yunet import YuNetDetector, to_bgr, to_yunet_row  # noqa: E402


def _row(x, y, w, h, score, landmarks=None):
    if landmarks is None:
        # right eye, left eye, nose tip, right mouth, left mouth
        landmarks = [
            x + 0.3 * w, y + 0.4 * h,
            x + 0.7 * w, y + 0.4 * h,
            x + 0.5 * w, y + 0.6 * h,
            x + 0.35 * w, y + 0.8 * h,
            x + 0.65 * w, y + 0.8 * h,
        ]  # fmt: skip
    return [x, y, w, h, *landmarks, score]


class FakeYuNet:
    """Records what the wrapper asks of ``cv2.FaceDetectorYN``."""

    def __init__(self, args):
        self.create_args = args
        self.input_sizes = []
        self.seen_shapes = []
        self.rows = None

    def setInputSize(self, size):  # noqa: N802 - OpenCV's name
        self.input_sizes.append(tuple(size))

    def detect(self, image):
        self.seen_shapes.append(image.shape)
        if self.rows is None:
            return 1, None
        return 1, np.asarray(self.rows, dtype=np.float32)


@pytest.fixture
def fake_model(monkeypatch):
    holder = {}

    def create(*args):
        holder["model"] = FakeYuNet(args)
        return holder["model"]

    monkeypatch.setattr(yunet.cv2.FaceDetectorYN, "create", staticmethod(create))
    detector = YuNetDetector("/models/yunet.onnx", score_threshold=0.8, nms_threshold=0.25)
    return detector, holder["model"]


def test_is_a_detector(fake_model):
    detector, _ = fake_model
    assert isinstance(detector, Detector)


def test_create_receives_path_and_thresholds(fake_model):
    _, model = fake_model
    path, config, size, score_thr, nms_thr, top_k = model.create_args
    assert path == "/models/yunet.onnx"
    assert config == ""
    assert size == (320, 320)
    assert (score_thr, nms_thr, top_k) == (0.8, 0.25, yunet.DEFAULT_TOP_K)


def test_no_faces_returns_empty(fake_model):
    detector, _ = fake_model
    assert detector.detect(np.zeros((240, 320, 3), dtype=np.uint8)) == []


def test_row_becomes_face_with_five_landmarks_in_order(fake_model):
    detector, model = fake_model
    lm = [10.0, 20.0, 30.0, 21.0, 20.0, 30.0, 12.0, 40.0, 28.0, 41.0]
    model.rows = [_row(5.4, 6.6, 30.2, 40.0, 0.93, lm)]

    (face,) = detector.detect(np.zeros((100, 100, 3), dtype=np.uint8))

    assert face.bbox == (5, 7, 31, 40)
    assert face.score == pytest.approx(0.93)
    assert face.landmarks.shape == (5, 2)
    assert face.landmarks.dtype == np.float32
    np.testing.assert_allclose(face.landmarks, np.asarray(lm).reshape(5, 2))
    # right eye lies left of left eye in the image (subject's point of view)
    assert face.landmarks[0, 0] < face.landmarks[1, 0]


def test_faces_sorted_strongest_first(fake_model):
    detector, model = fake_model
    model.rows = [
        _row(0, 0, 20, 20, 0.81),
        _row(40, 0, 20, 20, 0.99),
        _row(0, 40, 20, 20, 0.90),
    ]

    faces = detector.detect(np.zeros((100, 100, 3), dtype=np.uint8))

    assert [f.score for f in faces] == pytest.approx([0.99, 0.90, 0.81])
    assert faces[0].bbox == (40, 0, 20, 20)


def test_box_clamped_to_frame_and_landmarks_kept(fake_model):
    detector, model = fake_model
    model.rows = [_row(-10, -5, 50, 40, 0.9)]

    (face,) = detector.detect(np.zeros((30, 30, 3), dtype=np.uint8))

    assert face.bbox == (0, 0, 30, 30)
    # landmarks are not clamped, so alignCrop sees what YuNet saw
    assert face.landmarks[0, 0] == pytest.approx(-10 + 0.3 * 50)


def test_box_fully_outside_frame_is_dropped(fake_model):
    detector, model = fake_model
    model.rows = [_row(200, 200, 20, 20, 0.9), _row(0, 0, 20, 20, 0.85)]

    faces = detector.detect(np.zeros((100, 100, 3), dtype=np.uint8))

    assert [f.bbox for f in faces] == [(0, 0, 20, 20)]


def test_input_size_set_on_first_frame_and_on_change_only(fake_model):
    detector, model = fake_model

    detector.detect(np.zeros((320, 320, 3), dtype=np.uint8))  # matches the initial size
    assert model.input_sizes == []

    detector.detect(np.zeros((480, 640, 3), dtype=np.uint8))
    detector.detect(np.zeros((480, 640, 3), dtype=np.uint8))
    detector.detect(np.zeros((240, 320, 3), dtype=np.uint8))
    assert model.input_sizes == [(640, 480), (320, 240)]


def test_input_size_is_width_height(fake_model):
    detector, model = fake_model
    detector.detect(np.zeros((360, 200, 3), dtype=np.uint8))
    assert model.input_sizes == [(200, 360)]


@pytest.mark.parametrize("shape", [(48, 64), (48, 64, 1), (48, 64, 4)])
def test_non_bgr_frames_converted_to_three_channels(fake_model, shape):
    detector, model = fake_model
    detector.detect(np.zeros(shape, dtype=np.uint8))
    assert model.seen_shapes == [(48, 64, 3)]


def test_to_bgr_keeps_gray_values():
    gray = np.arange(12, dtype=np.uint8).reshape(3, 4)
    bgr = to_bgr(gray)
    assert bgr.shape == (3, 4, 3)
    for channel in range(3):
        np.testing.assert_array_equal(bgr[:, :, channel], gray)


def test_to_bgr_passes_bgr_through():
    frame = np.zeros((4, 4, 3), dtype=np.uint8)
    assert to_bgr(frame) is frame


def test_to_bgr_rejects_unknown_shape():
    with pytest.raises(ValueError):
        to_bgr(np.zeros((4, 4, 2), dtype=np.uint8))


def test_to_yunet_row_round_trips(fake_model):
    detector, model = fake_model
    raw = _row(10, 12, 40, 44, 0.95)
    model.rows = [raw]

    (face,) = detector.detect(np.zeros((100, 100, 3), dtype=np.uint8))
    row = to_yunet_row(face)

    assert row.shape == (yunet.YUNET_ROW_LEN,)
    assert row.dtype == np.float32
    np.testing.assert_allclose(row, np.asarray(raw, dtype=np.float32), rtol=1e-6)


def test_to_yunet_row_rejects_face_without_yunet_landmarks():
    with pytest.raises(ValueError):
        to_yunet_row(Face(bbox=(0, 0, 10, 10)))


def test_fake_matches_real_opencv_api():
    """The fake must not drift from the OpenCV build we ship against."""
    assert hasattr(cv2, "FaceDetectorYN")
    assert hasattr(cv2.FaceDetectorYN, "create")


def test_warmup_runs_one_detection_at_the_current_size(fake_model):
    detector, model = fake_model

    detector.warmup()

    assert model.seen_shapes == [(320, 320, 3)]
    assert model.input_sizes == []


def test_warmup_with_a_size_sets_the_input_size(fake_model):
    detector, model = fake_model

    detector.warmup((640, 480))
    detector.detect(np.zeros((480, 640, 3), dtype=np.uint8))

    assert model.seen_shapes == [(480, 640, 3), (480, 640, 3)]
    assert model.input_sizes == [(640, 480)]


def test_warmup_ignores_what_it_detects(fake_model):
    detector, model = fake_model
    model.rows = [_row(0, 0, 20, 20, 0.9)]

    assert detector.warmup() is None
