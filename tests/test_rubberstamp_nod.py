"""Tests for the nod rubberstamp on dlib and on detector landmarks (YuNet)."""

import configparser
import sys
from pathlib import Path

import numpy as np
import pytest

SRC_DIR = str(Path(__file__).resolve().parents[1] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth.interfaces import Detector, Face  # noqa: E402
from auth.onnx.yunet import YUNET_LANDMARKS  # noqa: E402
from rubberstamps import nod as nod_module  # noqa: E402
from rubberstamps.nod import NodTracker, dlib_source, landmark_source, nod  # noqa: E402

EYE_DISTANCE = 50.0


def _landmarks(nose_x, nose_y):
    # right eye, left eye, nose tip, right mouth, left mouth
    return np.array(
        [
            [nose_x - EYE_DISTANCE / 2, nose_y - 30],
            [nose_x + EYE_DISTANCE / 2, nose_y - 30],
            [nose_x, nose_y],
            [nose_x - 15, nose_y + 25],
            [nose_x + 15, nose_y + 25],
        ],
        dtype=np.float32,
    )


def _face(nose_x, nose_y):
    return Face((0, 0, 100, 100), _landmarks(nose_x, nose_y), score=0.95)


class ScriptedDetector(Detector):
    """Returns one scripted list of faces per call, then no faces."""

    landmark_names = YUNET_LANDMARKS

    def __init__(self, frames):
        self.frames = list(frames)

    def detect(self, frame):
        return self.frames.pop(0) if self.frames else []


class NoLandmarkDetector(Detector):
    def detect(self, frame):
        return [Face((0, 0, 10, 10))]


class FakeCapture:
    def read_frame(self):
        return True, np.zeros((4, 4), dtype=np.uint8)


class PassThroughClahe:
    def apply(self, frame):
        return frame


def _nose_path(*moves):
    """Faces whose nose steps by each (dx, dy) in turn, starting at (100, 100)."""
    x, y = 100.0, 100.0
    faces = [[_face(x, y)]]
    for dx, dy in moves:
        x, y = x + dx, y + dy
        faces.append([_face(x, y)])
    return faces


# 10 px on a 50 px eye distance is a 20 % movement, above min_distance=12
NOD = _nose_path((0, 10), (0, -10), (0, 10))
SHAKE = _nose_path((10, 0), (-10, 0), (10, 0))
STILL = _nose_path((0, 0), (0, 0), (0, 0))


def _stamp(detector=None, timeout=5.0, failsafe=True, face_detector=None, pose_predictor=None):
    stamp = nod()
    stamp.config = configparser.ConfigParser()
    stamp.gtk_proc = None
    stamp.verbose = False
    stamp.video_capture = FakeCapture()
    stamp.clahe = PassThroughClahe()
    stamp.face_detector = face_detector
    stamp.pose_predictor = pose_predictor
    stamp.detector = detector
    stamp.options = {"timeout": timeout, "failsafe": failsafe}
    stamp.declare_config()
    stamp.options["min_distance"] = 12
    return stamp


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(nod_module.time, "sleep", lambda seconds: None)


@pytest.fixture
def warnings(monkeypatch):
    logged = []
    monkeypatch.setattr(nod_module.syslog, "syslog", lambda level, msg: logged.append(msg))
    return logged


class TestNodTracker:
    def test_vertical_movement_back_and_forth_is_a_nod(self):
        tracker = NodTracker(min_distance=12, min_directions=2)

        assert tracker.update(50, 100, 100) is None
        assert tracker.update(50, 100, 110) is None
        assert tracker.update(50, 100, 100) is True

    def test_horizontal_movement_back_and_forth_is_a_shake(self):
        tracker = NodTracker(min_distance=12, min_directions=2)

        tracker.update(50, 100, 100)
        tracker.update(50, 110, 100)
        assert tracker.update(50, 100, 100) is False

    def test_movement_below_min_distance_is_ignored(self):
        tracker = NodTracker(min_distance=12, min_directions=2)

        # 5 px on a 50 px eye distance is 10 %
        for y in (100, 105, 100, 105, 100):
            assert tracker.update(50, 100, y) is None

    def test_movement_is_relative_to_eye_distance(self):
        far = NodTracker(min_distance=12, min_directions=2)
        near = NodTracker(min_distance=12, min_directions=2)

        # The same 10 px is 20 % of a small face but only 5 % of a large one
        far.update(50, 100, 100)
        far.update(50, 100, 110)
        near.update(200, 100, 100)
        near.update(200, 100, 110)

        assert far.update(50, 100, 100) is True
        assert near.update(200, 100, 100) is None

    def test_same_direction_twice_counts_once(self):
        tracker = NodTracker(min_distance=12, min_directions=2)

        tracker.update(50, 100, 100)
        tracker.update(50, 100, 110)
        assert tracker.update(50, 100, 120) is None


class TestSources:
    def test_landmark_source_reads_eyes_and_nose(self):
        sample = landmark_source(ScriptedDetector([[_face(120, 80)]]))

        eye_distance, nose_x, nose_y = sample(None)

        assert eye_distance == pytest.approx(EYE_DISTANCE)
        assert (nose_x, nose_y) == (120, 80)

    def test_landmark_source_needs_exactly_one_face(self):
        sample = landmark_source(ScriptedDetector([[], [_face(1, 1), _face(2, 2)]]))

        assert sample(None) is None
        assert sample(None) is None

    def test_detector_without_named_landmarks_has_no_source(self):
        assert landmark_source(NoLandmarkDetector()) is None

    def test_dlib_source_uses_eye_corners_and_nose(self):
        class Point:
            def __init__(self, x, y):
                self.x, self.y = x, y

        class Shape:
            points = {0: Point(150, 60), 2: Point(90, 60), 4: Point(120, 90)}

            def part(self, index):
                return self.points[index]

        sample = dlib_source(lambda frame, upsample: ["rect"], lambda frame, rect: Shape())

        assert sample(None) == (60, 120, 90)

    def test_dlib_is_preferred_when_loaded(self):
        stamp = _stamp(
            detector=ScriptedDetector([]),
            face_detector=lambda frame, upsample: [],
            pose_predictor=lambda frame, rect: None,
        )

        assert stamp.source().__qualname__.startswith("dlib_source")


class TestRunOnLandmarks:
    def test_nod_confirms(self):
        assert _stamp(ScriptedDetector(NOD)).run() is True

    def test_shake_aborts(self):
        assert _stamp(ScriptedDetector(SHAKE)).run() is False

    @pytest.mark.parametrize("failsafe, expected", [(True, False), (False, True)])
    def test_timeout_follows_failsafe(self, failsafe, expected):
        stamp = _stamp(ScriptedDetector(STILL), timeout=0.05, failsafe=failsafe)

        assert stamp.run() is expected

    @pytest.mark.parametrize("failsafe, expected", [(True, False), (False, True)])
    def test_untrackable_pipeline_warns_and_follows_failsafe(
        self, failsafe, expected, warnings, capsys
    ):
        stamp = _stamp(NoLandmarkDetector(), failsafe=failsafe)

        assert stamp.run() is expected
        assert "cannot run" in capsys.readouterr().out
        assert any("cannot run" in message for message in warnings)

    def test_no_detector_at_all_warns_and_fails_closed(self, warnings):
        assert _stamp(None).run() is False
        assert warnings
