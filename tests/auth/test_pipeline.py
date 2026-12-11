import math
import sys
from pathlib import Path

import numpy as np
import pytest

# Path setup
SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth.detector_factory import PipelineBundle  # noqa: E402
from auth.interfaces import (  # noqa: E402
    Detector,
    Embedding,
    Face,
    LivenessCheck,
    LivenessResult,
    Recognizer,
)
from auth.pipeline import Pipeline, Scoring  # noqa: E402
from auth.template_store import Template, TemplateSet  # noqa: E402

SPACE = "test-space"
FRAME = np.zeros((4, 4, 3), dtype=np.uint8)
GRAY = np.zeros((4, 4), dtype=np.uint8)

NEAR = Face((0, 0, 10, 10))
FAR = Face((20, 20, 10, 10))


class FakeDetector(Detector):
    def __init__(self, faces):
        self.faces = faces
        self.frames = []

    def detect(self, frame):
        self.frames.append(frame)
        return list(self.faces)


class FakeRecognizer(Recognizer):
    """Embeds each face to a fixed vector, keyed by its box."""

    def __init__(self, vectors, model_id=SPACE):
        self.vectors = vectors
        self._model_id = model_id
        self.embedded = []

    @property
    def model_id(self):
        return self._model_id

    @property
    def dim(self):
        return 2

    def embed(self, frame, face):
        self.embedded.append(face)
        return Embedding(np.asarray(self.vectors[face.bbox], np.float32), self._model_id, 2)


class FakeLiveness(LivenessCheck):
    def __init__(self, live_boxes):
        self.live_boxes = live_boxes

    def check(self, frame, face):
        passed = face.bbox in self.live_boxes
        return LivenessResult(passed=passed, score=1.0 if passed else 0.0)


def _templates():
    """Two templates; matrix rows 0 and 1 belong to 'alice', row 2 to 'bob'."""
    alice = Template(1, "alice", 0, SPACE, np.array([[1, 0], [0.9, 0]], np.float32))
    bob = Template(2, "bob", 0, SPACE, np.array([[0, 1]], np.float32))
    matrix = np.vstack([alice.embeddings, bob.embeddings])
    return TemplateSet(SPACE, [alice, bob], matrix, np.array([0, 0, 1], np.intp))


def _pipeline(faces=(NEAR, FAR), liveness=None, model_id=SPACE, threshold=0.35):
    vectors = {NEAR.bbox: [0.9, 0.1], FAR.bbox: [-1, -1]}
    bundle = PipelineBundle(
        backend="fake",
        detector=FakeDetector(faces),
        recognizer=FakeRecognizer(vectors, model_id),
        liveness=liveness,
    )
    return Pipeline(bundle, _templates(), threshold)


def test_rejects_templates_from_another_space():
    with pytest.raises(ValueError, match="test-space"):
        _pipeline(model_id="other-space")


def test_match_accepts_nearest_template_within_threshold():
    pipeline = _pipeline()

    result = pipeline.match(FRAME, NEAR)

    assert result.accepted
    assert result.row == 1
    assert result.distance == pytest.approx(0.1)
    assert pipeline.owner_of(result).label == "alice"


def test_match_rejects_beyond_threshold():
    result = _pipeline().match(FRAME, FAR)

    assert not result.accepted
    assert result.distance > 0.35


def test_scan_detects_on_detect_frame_and_embeds_from_frame():
    pipeline = _pipeline()

    results = list(pipeline.scan(FRAME, GRAY))

    assert pipeline.bundle.detector.frames == [GRAY]
    assert [r.face for r in results] == [NEAR, FAR]
    assert [r.accepted for r in results] == [True, False]


def test_scan_defaults_to_detecting_on_frame():
    pipeline = _pipeline()

    list(pipeline.scan(FRAME))

    assert pipeline.bundle.detector.frames == [FRAME]


def test_scan_is_lazy_so_callers_can_stop_at_first_match():
    pipeline = _pipeline()

    first = next(pipeline.scan(FRAME))

    assert first.accepted
    assert pipeline.bundle.recognizer.embedded == [NEAR]


def test_failed_liveness_skips_embedding():
    pipeline = _pipeline(liveness=FakeLiveness(live_boxes=set()))

    result = pipeline.match(FRAME, NEAR)

    assert not result.accepted
    assert result.row == -1
    assert math.isinf(result.distance)
    assert result.liveness is not None and not result.liveness.passed
    assert pipeline.bundle.recognizer.embedded == []
    assert pipeline.owner_of(result) is None


def test_passed_liveness_is_reported_with_the_match():
    result = _pipeline(liveness=FakeLiveness(live_boxes={NEAR.bbox})).match(FRAME, NEAR)

    assert result.accepted
    assert result.liveness is not None and result.liveness.passed


class SimilarityRecognizer(FakeRecognizer):
    @property
    def metric(self):
        return "similarity"


def test_similarity_recognizer_accepts_scores_at_or_above_threshold():
    vectors = {NEAR.bbox: [0.9, 0.1], FAR.bbox: [-1, -1]}
    bundle = PipelineBundle(
        backend="fake",
        detector=FakeDetector([NEAR, FAR]),
        recognizer=SimilarityRecognizer(vectors),
        liveness=None,
    )
    pipeline = Pipeline(bundle, _templates(), threshold=0.5)

    near, far = pipeline.scan(FRAME)

    assert near.metric == "similarity"
    assert near.row == 0
    assert near.accepted
    assert near.distance == pytest.approx(0.9)
    assert not far.accepted


def test_failed_liveness_is_never_accepted_under_either_metric():
    liveness = FakeLiveness(live_boxes=set())
    vectors = {NEAR.bbox: [0.9, 0.1]}
    for recognizer in (FakeRecognizer(vectors), SimilarityRecognizer(vectors)):
        bundle = PipelineBundle(
            backend="fake",
            detector=FakeDetector([NEAR]),
            recognizer=recognizer,
            liveness=liveness,
        )
        result = Pipeline(bundle, _templates(), threshold=0.35).match(FRAME, NEAR)

        assert not result.accepted
        assert result.row == -1


def _config(text=""):
    import configparser

    config = configparser.ConfigParser()
    config.read_string(text)
    return config


def test_scoring_for_distance_uses_video_certainty_over_ten():
    scoring = Scoring.from_config(_config("[video]\ncertainty = 4.2\n"), FakeRecognizer({}))

    assert scoring.metric == "distance"
    assert scoring.threshold == pytest.approx(0.42)
    assert scoring.reported_threshold == pytest.approx(4.2)
    assert scoring.report(0.1) == pytest.approx(1.0)


def test_scoring_for_similarity_uses_recognition_threshold_as_is():
    config = _config("[video]\ncertainty = 4.2\n[recognition]\nthreshold = 0.5\n")

    scoring = Scoring.from_config(config, SimilarityRecognizer({}))

    assert scoring.metric == "similarity"
    assert scoring.threshold == pytest.approx(0.5)
    assert scoring.reported_threshold == pytest.approx(0.5)
    assert scoring.report(0.7) == pytest.approx(0.7)


def test_scoring_defaults():
    assert Scoring.from_config(_config(), FakeRecognizer({})).threshold == pytest.approx(0.35)
    assert Scoring.from_config(_config(), SimilarityRecognizer({})).threshold == pytest.approx(
        0.363
    )


def test_scoring_better_follows_the_metric():
    distance = Scoring.from_config(_config(), FakeRecognizer({}))
    similarity = Scoring.from_config(_config(), SimilarityRecognizer({}))

    assert distance.better(None, 0.4) == 0.4
    assert distance.better(0.4, 0.2) == 0.2
    assert similarity.better(0.4, 0.2) == 0.4
    assert distance.report(None) is None


def test_scoring_names_the_score_after_its_scale():
    assert Scoring.from_config(_config(), FakeRecognizer({})).score_name == "certainty"
    assert Scoring.from_config(_config(), SimilarityRecognizer({})).score_name == "similarity"
