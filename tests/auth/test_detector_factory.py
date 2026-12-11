import sys
from configparser import ConfigParser
from pathlib import Path
from types import ModuleType

import pytest

# Path setup
SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth import detector_factory  # noqa: E402
from auth.detector_factory import (  # noqa: E402
    DetectorFactoryError,
    create_pipeline,
    selected_pipeline,
)
from auth.interfaces import Detector, Recognizer  # noqa: E402
from auth.template_store import LEGACY_MODEL_IDS  # noqa: E402


@pytest.fixture(autouse=True)
def _empty_cache(monkeypatch):
    monkeypatch.setattr(detector_factory, "_pipeline_cache", {})


def _make_config(
    *, backend: str, use_cnn: bool = False, pipeline: str | None = None
) -> ConfigParser:
    core = {
        "detector_backend": backend,
        "use_cnn": "true" if use_cnn else "false",
    }
    if pipeline is not None:
        core["pipeline"] = pipeline
    config = ConfigParser()
    config.read_dict({"core": core})
    return config


def _install_detector_module(monkeypatch, module_name: str, class_name: str, cls):
    detectors_pkg = ModuleType("detectors")
    detectors_pkg.__path__ = []
    detector_module = ModuleType(module_name)
    setattr(detector_module, class_name, cls)

    monkeypatch.setitem(sys.modules, "detectors", detectors_pkg)
    monkeypatch.setitem(sys.modules, module_name, detector_module)


class FakeDlibDetector:
    def __init__(self, cnn=False):
        self.cnn = cnn
        self.detector = object()
        self.pose_predictor = object()


def _install_fake_dlib(monkeypatch):
    monkeypatch.setitem(sys.modules, "dlib", ModuleType("dlib"))
    monkeypatch.delitem(sys.modules, "auth.legacy.dlib_backend", raising=False)
    _install_detector_module(
        monkeypatch, "detectors.dlib_detector", "DlibDetector", FakeDlibDetector
    )


def test_dlib_builds_legacy_pipeline(monkeypatch):
    _install_fake_dlib(monkeypatch)

    bundle = create_pipeline(_make_config(backend="dlib", use_cnn=True))

    assert bundle.backend == "dlib"
    assert isinstance(bundle.detector, Detector)
    assert isinstance(bundle.recognizer, Recognizer)
    assert bundle.recognizer.model_id == LEGACY_MODEL_IDS["dlib"]
    assert bundle.liveness is None


def test_dlib_stages_share_one_backend_and_expose_legacy_handles(monkeypatch):
    _install_fake_dlib(monkeypatch)

    bundle = create_pipeline(_make_config(backend="dlib", use_cnn=True))

    backend = bundle.detector._backend
    assert backend.cnn is True
    assert bundle.recognizer._backend is backend
    assert bundle.legacy_face_detector is backend.detector
    assert bundle.legacy_pose_predictor is backend.pose_predictor


def test_mediapipe_builds_legacy_pipeline(monkeypatch):
    class FakeMediaPipeDetector:
        pass

    _install_detector_module(
        monkeypatch,
        "detectors.mediapipe_detector",
        "MediaPipeDetector",
        FakeMediaPipeDetector,
    )

    bundle = create_pipeline(_make_config(backend="mediapipe"))

    assert bundle.backend == "mediapipe"
    assert isinstance(bundle.detector, Detector)
    assert isinstance(bundle.recognizer, Recognizer)
    assert bundle.recognizer.model_id == LEGACY_MODEL_IDS["mediapipe"]
    assert bundle.legacy_face_detector is None
    assert bundle.legacy_pose_predictor is None


def test_pipeline_is_cached_per_config(monkeypatch):
    _install_fake_dlib(monkeypatch)

    first = create_pipeline(_make_config(backend="dlib"))

    assert create_pipeline(_make_config(backend="dlib")) is first
    assert create_pipeline(_make_config(backend="dlib", use_cnn=True)) is not first


def test_unsupported_backend_raises_factory_error():
    with pytest.raises(DetectorFactoryError, match="Unsupported detector backend"):
        create_pipeline(_make_config(backend="unknown"))


def test_pipeline_defaults_to_legacy():
    assert selected_pipeline(_make_config(backend="dlib")) == "legacy"


def test_pipeline_value_is_case_and_whitespace_insensitive():
    assert selected_pipeline(_make_config(backend="dlib", pipeline="  ONNX ")) == "onnx"


def test_explicit_legacy_pipeline_builds_the_detector_backend(monkeypatch):
    _install_fake_dlib(monkeypatch)

    bundle = create_pipeline(_make_config(backend="dlib", pipeline="legacy"))

    assert bundle.backend == "dlib"


@pytest.fixture
def no_onnx_models(monkeypatch, tmp_path):
    """Point the onnx model paths at files that do not exist."""
    import paths_factory

    monkeypatch.setattr(paths_factory, "yunet_model_path", lambda: str(tmp_path / "yunet.onnx"))
    monkeypatch.setattr(paths_factory, "sface_model_path", lambda: str(tmp_path / "sface.onnx"))


@pytest.fixture
def fake_onnx(monkeypatch, tmp_path):
    """Model files that exist, and fake YuNet / SFace classes that record their arguments."""
    import paths_factory
    from auth.onnx import sface, yunet

    for name in ("yunet.onnx", "sface.onnx"):
        (tmp_path / name).write_bytes(b"")
    monkeypatch.setattr(paths_factory, "yunet_model_path", lambda: str(tmp_path / "yunet.onnx"))
    monkeypatch.setattr(paths_factory, "sface_model_path", lambda: str(tmp_path / "sface.onnx"))

    built = {}

    class FakeYuNet(Detector):
        def __init__(self, path, score_threshold, nms_threshold):
            built["detector"] = self
            self.args = (path, score_threshold, nms_threshold)
            self.warmed_up = False

        def warmup(self, size=None):
            self.warmed_up = True

        def detect(self, frame):
            return []

    class FakeSFace(Recognizer):
        def __init__(self, path, model_id):
            built["recognizer"] = self
            self.args = (path, model_id)

        model_id = property(lambda self: self.args[1])
        dim = property(lambda self: 128)

        def embed(self, frame, face):
            raise NotImplementedError

    monkeypatch.setattr(yunet, "YuNetDetector", FakeYuNet)
    monkeypatch.setattr(sface, "SFaceRecognizer", FakeSFace)
    return type("FakeOnnx", (), {"dir": tmp_path, "built": built})()


def test_onnx_pipeline_builds_yunet_and_sface(fake_onnx):
    bundle = create_pipeline(_make_config(backend="dlib", pipeline="onnx"))

    detector, recognizer = fake_onnx.built["detector"], fake_onnx.built["recognizer"]
    assert bundle.backend == "onnx"
    assert bundle.detector is detector
    assert bundle.recognizer is recognizer
    assert bundle.liveness is None
    assert bundle.legacy_face_detector is None
    assert bundle.legacy_pose_predictor is None
    assert detector.args == (str(fake_onnx.dir / "yunet.onnx"), 0.9, 0.3)
    assert recognizer.args == (str(fake_onnx.dir / "sface.onnx"), "sface-2021dec")
    assert detector.warmed_up


def test_onnx_pipeline_reads_recognition_settings(fake_onnx):
    config = _make_config(backend="dlib", pipeline="onnx")
    config.read_dict(
        {
            "recognition": {
                "model_id": "sface-custom",
                "detector_score_threshold": "0.7",
                "detector_nms_threshold": "0.4",
            }
        }
    )

    create_pipeline(config)

    assert fake_onnx.built["detector"].args[1:] == (0.7, 0.4)
    assert fake_onnx.built["recognizer"].args[1] == "sface-custom"


def test_onnx_pipeline_without_models_names_fetch_models(no_onnx_models):
    with pytest.raises(DetectorFactoryError, match="secureEye fetch-models"):
        create_pipeline(_make_config(backend="dlib", pipeline="onnx"))


def test_onnx_model_load_error_becomes_factory_error(fake_onnx, monkeypatch):
    import cv2
    from auth.onnx import yunet

    def broken(*args, **kwargs):
        raise cv2.error("bad model")

    monkeypatch.setattr(yunet, "YuNetDetector", broken)

    with pytest.raises(DetectorFactoryError, match="Could not load the ONNX models"):
        create_pipeline(_make_config(backend="dlib", pipeline="onnx"))


def test_onnx_pipeline_is_cached(fake_onnx):
    config = _make_config(backend="dlib", pipeline="onnx")

    assert create_pipeline(config) is create_pipeline(config)


def test_cache_key_follows_recognition_settings():
    default = _make_config(backend="dlib", pipeline="onnx")
    custom = _make_config(backend="dlib", pipeline="onnx")
    custom.read_dict({"recognition": {"model_id": "sface-custom"}})

    assert detector_factory._cache_key(default) != detector_factory._cache_key(custom)


@pytest.mark.skipif(
    not (Path(SRC_DIR) / "onnx-models" / "face_recognition_sface_2021dec.onnx").exists(),
    reason="ONNX models not fetched",
)
def test_onnx_pipeline_loads_the_real_models():
    from auth.onnx.sface import SFaceRecognizer
    from auth.onnx.yunet import YuNetDetector

    bundle = create_pipeline(_make_config(backend="dlib", pipeline="onnx"))

    assert isinstance(bundle.detector, YuNetDetector)
    assert isinstance(bundle.recognizer, SFaceRecognizer)
    assert bundle.recognizer.metric == "similarity"


def test_unsupported_pipeline_raises_factory_error():
    with pytest.raises(DetectorFactoryError, match="Unsupported pipeline: 'tflite'"):
        create_pipeline(_make_config(backend="dlib", pipeline="tflite"))


def test_cache_key_separates_pipelines():
    legacy = _make_config(backend="dlib", pipeline="legacy")
    onnx = _make_config(backend="dlib", pipeline="onnx")

    assert detector_factory._cache_key(legacy) != detector_factory._cache_key(onnx)


def test_failed_onnx_build_is_not_cached(no_onnx_models):
    config = _make_config(backend="dlib", pipeline="onnx")

    with pytest.raises(DetectorFactoryError):
        create_pipeline(config)

    assert detector_factory._pipeline_cache == {}


def test_cache_key_ignores_legacy_keys_under_onnx():
    dlib = _make_config(backend="dlib", use_cnn=True, pipeline="onnx")
    mediapipe = _make_config(backend="mediapipe", pipeline="onnx")

    assert detector_factory._cache_key(dlib) == detector_factory._cache_key(mediapipe)


def test_onnx_pipeline_logs_ignored_legacy_keys(monkeypatch, no_onnx_models):
    messages = []
    monkeypatch.setattr(
        detector_factory.syslog,
        "syslog",
        lambda priority, message: messages.append((priority, message)),
    )

    with pytest.raises(DetectorFactoryError):
        create_pipeline(_make_config(backend="dlib", pipeline="onnx"))

    assert messages == [
        (
            detector_factory.syslog.LOG_DEBUG,
            "secureEye: pipeline = onnx ignores detector_backend, use_cnn in [core]",
        )
    ]


def test_missing_pipeline_key_builds_the_legacy_bundle(monkeypatch):
    _install_fake_dlib(monkeypatch)
    implicit = _make_config(backend="dlib")
    explicit = _make_config(backend="dlib", pipeline="legacy")

    assert detector_factory._cache_key(implicit) == detector_factory._cache_key(explicit)
    assert create_pipeline(implicit) is create_pipeline(explicit)
