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


def test_onnx_pipeline_is_not_available_yet():
    with pytest.raises(DetectorFactoryError, match="pipeline = onnx is not available yet"):
        create_pipeline(_make_config(backend="dlib", pipeline="onnx"))


def test_unsupported_pipeline_raises_factory_error():
    with pytest.raises(DetectorFactoryError, match="Unsupported pipeline: 'tflite'"):
        create_pipeline(_make_config(backend="dlib", pipeline="tflite"))


def test_cache_key_separates_pipelines():
    legacy = _make_config(backend="dlib", pipeline="legacy")
    onnx = _make_config(backend="dlib", pipeline="onnx")

    assert detector_factory._cache_key(legacy) != detector_factory._cache_key(onnx)


def test_failed_onnx_build_is_not_cached():
    config = _make_config(backend="dlib", pipeline="onnx")

    with pytest.raises(DetectorFactoryError):
        create_pipeline(config)

    assert detector_factory._pipeline_cache == {}


def test_cache_key_ignores_legacy_keys_under_onnx():
    dlib = _make_config(backend="dlib", use_cnn=True, pipeline="onnx")
    mediapipe = _make_config(backend="mediapipe", pipeline="onnx")

    assert detector_factory._cache_key(dlib) == detector_factory._cache_key(mediapipe)


def test_onnx_pipeline_logs_ignored_legacy_keys(monkeypatch):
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
