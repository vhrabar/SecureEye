"""
Enroll and log in under ``pipeline = onnx``, and switch pipelines, end to end
"""

import configparser
import json
import sys
from pathlib import Path

import numpy as np
import pytest

# Path setup
SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import paths_factory  # noqa: E402
from auth import detector_factory, template_store  # noqa: E402
from auth import session as session_module  # noqa: E402
from auth.capture import FrameStream  # noqa: E402
from auth.detector_factory import create_pipeline  # noqa: E402
from auth.enrollment import EnrollResult, EnrollSession  # noqa: E402
from auth.errors import ExitCode  # noqa: E402
from auth.interfaces import Detector, Embedding, Face, Recognizer  # noqa: E402
from auth.session import AuthSession  # noqa: E402
from auth.template_store import LEGACY_MODEL_ID  # noqa: E402

from .test_capture import BRIGHT, FakeCapture  # noqa: E402

SFACE = "sface-2021dec"
FACE = Face((4, 8, 12, 16))


def _unit(*values):
    vector = np.zeros(128, np.float32)
    vector[: len(values)] = values
    return vector / np.linalg.norm(vector)


# Whose face is in front of the fake camera: the cosine similarity of ALICE and BOB is 0.
ALICE = _unit(1.0)
BOB = _unit(0.0, 1.0)
# ALICE in bad light: a similarity of 0.9 with her template
ALICE_DIM = _unit(0.9, np.sqrt(1 - 0.81))
# A dlib template: 128 floats in another embedding space
DLIB_DATA = [0.05] * 128

ONNX_CONFIG = """
[core]
pipeline = onnx

[recognition]
threshold = 0.363

[video]
timeout = 2
max_height = 32
certainty = 3.5
"""

LEGACY_CONFIG = """
[core]
pipeline = legacy
detector_backend = dlib

[video]
timeout = 2
max_height = 32
certainty = 3.5
"""


class FakeYuNet(Detector):
    """Finds the one face on every frame."""

    def __init__(self, path, score_threshold, nms_threshold):
        pass

    def warmup(self, size=None):
        pass

    def detect(self, frame):
        return [FACE]


class FakeSFace(Recognizer):
    """Embeds whoever ``person`` says is in front of the camera."""

    person = ALICE

    def __init__(self, path, model_id):
        self._model_id = model_id

    model_id = property(lambda self: self._model_id)
    dim = property(lambda self: 128)
    metric = property(lambda self: "similarity")

    def embed(self, frame, face):
        return Embedding(FakeSFace.person, self._model_id, 128)


def _camera(config, transform=True):
    return FrameStream(
        config, capture_factory=lambda _c: FakeCapture([BRIGHT]), transform=transform
    )


class Flow:
    """Enroll and log in alice through the real factory, store and session."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmp_path = tmp_path
        self.monkeypatch = monkeypatch
        self.file = tmp_path / "models" / "alice.dat"

    @property
    def person(self):
        return FakeSFace.person

    @person.setter
    def person(self, vector):
        self.monkeypatch.setattr(FakeSFace, "person", vector)

    def enroll(self, label="desk", replace=False):
        config = configparser.ConfigParser()
        config.read_string(ONNX_CONFIG)
        session = EnrollSession(config, create_pipeline(config), stream_factory=_camera)
        return session.run("alice", label, replace=replace)

    def login(self, body=ONNX_CONFIG):
        path = self.tmp_path / "config.ini"
        path.write_text(body.strip() + "\n", encoding="utf-8")
        self.monkeypatch.setattr(session_module, "FrameStream", lambda config: _camera(config))
        return AuthSession(str(path)).run("alice")


@pytest.fixture
def flow(tmp_path, monkeypatch):
    """Fake models, an isolated models directory, and a fake camera showing ``flow.person``."""
    from auth.onnx import sface, yunet

    models_dir = tmp_path / "models"
    models_dir.mkdir()
    monkeypatch.setattr(
        paths_factory, "user_model_path", lambda user: str(models_dir / f"{user}.dat")
    )
    for name in ("yunet.onnx", "sface.onnx"):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(paths_factory, "yunet_model_path", lambda: str(tmp_path / "yunet.onnx"))
    monkeypatch.setattr(paths_factory, "sface_model_path", lambda: str(tmp_path / "sface.onnx"))
    monkeypatch.setattr(detector_factory, "_pipeline_cache", {})
    monkeypatch.setattr(yunet, "YuNetDetector", FakeYuNet)
    monkeypatch.setattr(sface, "SFaceRecognizer", FakeSFace)
    return Flow(tmp_path, monkeypatch)


def _write_dlib_template(path: Path) -> dict:
    entry = {
        "id": 0,
        "label": "dlib desk",
        "created": 1700000000,
        "model_id": LEGACY_MODEL_ID,
        "dim": 128,
        "data": [DLIB_DATA],
    }
    path.write_text(json.dumps({"version": 2, "templates": [entry]}), encoding="utf-8")
    return entry


def _entries(path: Path, model_id: str) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return [entry for entry in payload["templates"] if entry["model_id"] == model_id]


def _assert_same_template(entry: dict, expected: dict) -> None:
    """
    Equal metadata, and equal embeddings at the store's float32 precision: a rewrite spells
    0.05 as 0.05000000074505806, the same float32.
    """
    assert {k: v for k, v in entry.items() if k != "data"} == {
        k: v for k, v in expected.items() if k != "data"
    }
    np.testing.assert_array_equal(
        np.asarray(entry["data"], np.float32), np.asarray(expected["data"], np.float32)
    )


def test_enroll_then_log_in_under_onnx(flow):
    outcome = flow.enroll()

    assert outcome.result is EnrollResult.SUCCESS
    assert outcome.template.model_id == SFACE
    assert [t.model_id for t in template_store.load_all("alice")] == [SFACE]
    assert flow.login() == int(ExitCode.SUCCESS)


def test_someone_else_is_not_logged_in_under_onnx(flow):
    flow.enroll()
    flow.person = BOB

    assert flow.login() == int(ExitCode.TIMEOUT_REACHED)


@pytest.mark.parametrize(
    ("threshold", "code"), [(0.85, ExitCode.SUCCESS), (0.95, ExitCode.TIMEOUT_REACHED)]
)
def test_onnx_login_matches_on_the_recognition_threshold(flow, threshold, code):
    flow.enroll()
    flow.person = ALICE_DIM

    config = ONNX_CONFIG.replace("threshold = 0.363", f"threshold = {threshold}")
    assert flow.login(config) == int(code)


def test_onnx_login_with_only_dlib_models_asks_for_re_enroll(flow, capsys):
    _write_dlib_template(flow.file)

    assert flow.login() == int(ExitCode.TEMPLATE_MODEL_MISMATCH)
    assert "re-enrollment is required" in capsys.readouterr().out


def test_switching_legacy_onnx_legacy_keeps_every_template(flow, monkeypatch):
    dlib_entry = _write_dlib_template(flow.file)

    # legacy -> onnx: the first SFace enrollment adds to the file
    assert flow.enroll().result is EnrollResult.SUCCESS
    assert flow.login() == int(ExitCode.SUCCESS)
    sface_entries = _entries(flow.file, SFACE)
    assert len(sface_entries) == 1

    # onnx -> legacy: the dlib template is unchanged and is what the session loads
    [kept] = _entries(flow.file, LEGACY_MODEL_ID)
    _assert_same_template(kept, dlib_entry)
    loaded = {}

    def fake_run_loop(self, config, templates):
        loaded["templates"] = templates
        return int(ExitCode.SUCCESS)

    monkeypatch.setattr(AuthSession, "_run_loop", fake_run_loop)
    assert flow.login(LEGACY_CONFIG) == int(ExitCode.SUCCESS)
    assert loaded["templates"].model_id == LEGACY_MODEL_ID
    assert [t.id for t in loaded["templates"].templates] == [0]

    # and back to onnx: the SFace template is still there, unchanged
    assert _entries(flow.file, SFACE) == sface_entries


def test_re_enroll_under_onnx_keeps_the_dlib_templates(flow):
    dlib_entry = _write_dlib_template(flow.file)
    flow.enroll("first")
    flow.enroll("second")

    outcome = flow.enroll("again", replace=True)

    assert outcome.result is EnrollResult.SUCCESS
    assert [entry["label"] for entry in _entries(flow.file, SFACE)] == ["again"]
    [kept] = _entries(flow.file, LEGACY_MODEL_ID)
    _assert_same_template(kept, dlib_entry)
    assert flow.login() == int(ExitCode.SUCCESS)


def test_removed_ids_are_not_reused_across_models(flow):
    _write_dlib_template(flow.file)
    newest = flow.enroll().template
    assert newest.id == 1

    kept = [t for t in template_store.load_all("alice") if t.id != newest.id]
    template_store.save("alice", kept)

    assert flow.enroll().template.id == 2
    assert sorted(t.id for t in template_store.load_all("alice")) == [0, 2]
