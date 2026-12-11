"""Pipeline backend factory for auth sessions."""

from __future__ import annotations

import os
import syslog
import threading
from dataclasses import dataclass
from typing import Any

from .interfaces import Detector, LivenessCheck, Recognizer


class DetectorFactoryError(RuntimeError):
    """Raised when a pipeline backend cannot be initialized."""


#: Accepted values for ``[core] pipeline``.
PIPELINES = ("legacy", "onnx")

#: ``[core]`` keys that only the legacy pipeline reads.
LEGACY_ONLY_KEYS = ("detector_backend", "use_cnn")

# cache built pipelines
_pipeline_cache: dict[tuple, PipelineBundle] = {}
_pipeline_cache_lock = threading.Lock()


def selected_pipeline(config) -> str:
    """
    Return the ``[core] pipeline`` value of ``config``.

    :param config: the config to read
    :return: one of :data:`PIPELINES`; ``legacy`` when the key is missing
    :raises DetectorFactoryError: if the value is not a known pipeline
    """
    pipeline = config.get("core", "pipeline", fallback="legacy").strip().lower()
    if pipeline not in PIPELINES:
        raise DetectorFactoryError(
            f"Unsupported pipeline: {pipeline!r} (expected one of: {', '.join(PIPELINES)})"
        )
    return pipeline


def _onnx_settings(config) -> tuple[str, float, float]:
    """
    Return the ``[recognition]`` settings the onnx bundle is built from.

    :return: ``(model_id, detector_score_threshold, detector_nms_threshold)``
    """
    from .onnx.yunet import DEFAULT_NMS_THRESHOLD, DEFAULT_SCORE_THRESHOLD
    from .template_store import active_model_id

    return (
        active_model_id(config),
        config.getfloat(
            "recognition", "detector_score_threshold", fallback=DEFAULT_SCORE_THRESHOLD
        ),
        config.getfloat("recognition", "detector_nms_threshold", fallback=DEFAULT_NMS_THRESHOLD),
    )


def _cache_key(config) -> tuple:
    pipeline = selected_pipeline(config)
    if pipeline == "onnx":
        return (pipeline, *_onnx_settings(config))
    backend = config.get("core", "detector_backend", fallback="dlib").strip().lower()
    use_cnn = config.getboolean("core", "use_cnn", fallback=False)
    return (pipeline, backend, use_cnn)


@dataclass
class PipelineBundle:
    """
    The stages one auth session runs, all behind the pipeline interfaces.

    ``legacy_face_detector`` / ``legacy_pose_predictor`` are the raw dlib
    handles the ``nod`` rubberstamp prefers when present; ``None`` on other
    backends, where it tracks ``detector``'s landmarks instead.
    """

    backend: str
    detector: Detector
    recognizer: Recognizer
    liveness: LivenessCheck | None = None
    legacy_face_detector: Any | None = None
    legacy_pose_predictor: Any | None = None


def _is_missing_module(exc: ModuleNotFoundError, *candidates: str) -> bool:
    return getattr(exc, "name", "") in candidates


def create_pipeline(config) -> PipelineBundle:
    """Return the pipeline for ``config``, building it once and caching it.

    The first call for a given backend configuration builds the backend; every
    subsequent call reuses the cached bundle.
    """
    key = _cache_key(config)
    with _pipeline_cache_lock:
        cached = _pipeline_cache.get(key)
        if cached is not None:
            return cached
        bundle = _build_pipeline(config)
        _pipeline_cache[key] = bundle
        return bundle


def _build_pipeline(config) -> PipelineBundle:
    """Create a pipeline from config.

    ``[core] pipeline`` picks the pipeline:
    - legacy (default): ``[core] detector_backend`` picks dlib (default) or mediapipe
    - onnx: YuNet + SFace, from the bundled ONNX models
    """
    if selected_pipeline(config) == "onnx":
        ignored = [key for key in LEGACY_ONLY_KEYS if config.has_option("core", key)]
        if ignored:
            syslog.syslog(
                syslog.LOG_DEBUG,
                f"secureEye: pipeline = onnx ignores {', '.join(ignored)} in [core]",
            )
        return _build_onnx_pipeline(config)

    backend = config.get("core", "detector_backend", fallback="dlib").strip().lower()

    if backend == "dlib":
        try:
            from detectors.dlib_detector import DlibDetector
        except ModuleNotFoundError as exc:
            if not _is_missing_module(exc, "detectors", "detectors.dlib_detector"):
                raise
            from secureEye.src.detectors.dlib_detector import DlibDetector
        from .legacy.dlib_backend import DlibFaceDetector, DlibRecognizer

        use_cnn = config.getboolean("core", "use_cnn", fallback=False)
        dlib_detector = DlibDetector(cnn=use_cnn)
        return PipelineBundle(
            backend="dlib",
            detector=DlibFaceDetector(dlib_detector),
            recognizer=DlibRecognizer(dlib_detector),
            legacy_face_detector=dlib_detector.detector,
            legacy_pose_predictor=dlib_detector.pose_predictor,
        )

    if backend == "mediapipe":
        try:
            from detectors.mediapipe_detector import MediaPipeDetector
        except ModuleNotFoundError as exc:
            if not _is_missing_module(exc, "detectors", "detectors.mediapipe_detector"):
                raise
            from secureEye.src.detectors.mediapipe_detector import MediaPipeDetector
        from .legacy.mediapipe_backend import MediaPipeFaceDetector, MediaPipeRecognizer

        mp_detector = MediaPipeDetector()
        return PipelineBundle(
            backend="mediapipe",
            detector=MediaPipeFaceDetector(mp_detector),
            recognizer=MediaPipeRecognizer(mp_detector),
        )

    raise DetectorFactoryError(f"Unsupported detector backend: {backend}")


def _build_onnx_pipeline(config) -> PipelineBundle:
    """
    Build the YuNet + SFace bundle and warm the detector up.

    :raises DetectorFactoryError: if a model file is missing or cannot be loaded
    """
    import cv2

    import paths_factory

    from .onnx.sface import SFaceRecognizer
    from .onnx.yunet import YuNetDetector

    yunet_path = paths_factory.yunet_model_path()
    sface_path = paths_factory.sface_model_path()
    missing = [path for path in (yunet_path, sface_path) if not os.path.isfile(path)]
    if missing:
        raise DetectorFactoryError(
            f"ONNX model files are missing: {', '.join(missing)}. "
            "Run 'sudo secureEye fetch-models', or set pipeline = legacy in [core]"
        )

    model_id, score_threshold, nms_threshold = _onnx_settings(config)
    try:
        detector = YuNetDetector(
            yunet_path, score_threshold=score_threshold, nms_threshold=nms_threshold
        )
        recognizer = SFaceRecognizer(sface_path, model_id=model_id)
        detector.warmup()
    except cv2.error as exc:
        raise DetectorFactoryError(f"Could not load the ONNX models: {exc}") from exc

    return PipelineBundle(backend="onnx", detector=detector, recognizer=recognizer)
