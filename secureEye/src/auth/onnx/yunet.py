"""
YuNet face detection (``cv2.FaceDetectorYN``) behind the :class:`Detector` seam.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from numpy.typing import NDArray

from ..interfaces import Detector, Face, Frame

#: Columns of one YuNet output row: box (4), landmarks (10), score (1).
YUNET_ROW_LEN = 15

#: Landmark order in a YuNet row, from the subject's point of view.
#: SFace's ``alignCrop`` relies on exactly this order.
YUNET_LANDMARKS = ("right_eye", "left_eye", "nose_tip", "right_mouth", "left_mouth")

DEFAULT_SCORE_THRESHOLD = 0.9
DEFAULT_NMS_THRESHOLD = 0.3
DEFAULT_TOP_K = 5000

#: Input size the model is created with, until the first frame sets the real one.
_INITIAL_INPUT_SIZE = (320, 320)


def to_bgr(frame: Frame) -> Frame:
    """
    Return ``frame`` as 3-channel BGR, as YuNet and SFace expect.

    Grayscale and IR frames, ``(H, W)`` or ``(H, W, 1)``, are expanded, BGRA is
    stripped of alpha, and BGR frames are returned unchanged.
    """
    if frame.ndim == 2 or (frame.ndim == 3 and frame.shape[2] == 1):
        return np.asarray(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR), dtype=np.uint8)
    if frame.ndim == 3 and frame.shape[2] == 4:
        return np.asarray(cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR), dtype=np.uint8)
    if frame.ndim == 3 and frame.shape[2] == 3:
        return frame
    raise ValueError(f"unsupported frame shape {frame.shape}")


def to_yunet_row(face: Face) -> NDArray[np.float32]:
    """
    Rebuild the 15-value YuNet row for ``face``, as ``FaceRecognizerSF.alignCrop`` takes it.

    The box comes back as integers; ``alignCrop`` reads only the landmark
    columns, so this loses nothing it needs.

    :raises ValueError: if ``face`` does not carry the 5 YuNet landmarks
    """
    if face.landmarks.shape != (len(YUNET_LANDMARKS), 2):
        raise ValueError(
            f"expected {len(YUNET_LANDMARKS)} YuNet landmarks, got shape {face.landmarks.shape}"
        )
    row = np.empty(YUNET_ROW_LEN, dtype=np.float32)
    row[0:4] = face.bbox
    row[4:14] = face.landmarks.ravel()
    row[14] = face.score
    return row


class YuNetDetector(Detector):
    """
    YuNet detection: boxes, 5 landmarks and a confidence per face.

    The model's input size follows the frame size: it is reset whenever a
    frame of a different size arrives.
    """

    landmark_names = YUNET_LANDMARKS

    def __init__(
        self,
        model_path: str | Path,
        score_threshold: float = DEFAULT_SCORE_THRESHOLD,
        nms_threshold: float = DEFAULT_NMS_THRESHOLD,
        top_k: int = DEFAULT_TOP_K,
    ) -> None:
        """
        :param model_path: the YuNet ``.onnx`` file
        :param score_threshold: faces scoring below this are dropped
        :param nms_threshold: IoU above which overlapping boxes are merged
        :param top_k: boxes kept before non-maximum suppression
        """
        self._model = cv2.FaceDetectorYN.create(
            str(model_path),
            "",
            _INITIAL_INPUT_SIZE,
            score_threshold,
            nms_threshold,
            top_k,
        )
        self._input_size = _INITIAL_INPUT_SIZE

    def warmup(self, size: tuple[int, int] | None = None) -> None:
        """
        Run one detection on a blank frame, so the first real frame does not
        pay for the model's lazy initialization.

        :param size: ``(width, height)`` of the frames to expect; the model
            keeps it as its input size. Default: the current input size.
        """
        width, height = self._input_size if size is None else size
        self.detect(np.zeros((height, width, 3), dtype=np.uint8))

    def detect(self, frame: Frame) -> list[Face]:
        image = to_bgr(frame)
        height, width = image.shape[:2]
        if (width, height) != self._input_size:
            self._model.setInputSize((width, height))
            self._input_size = (width, height)

        _, rows = self._model.detect(image)
        if rows is None:
            return []

        faces = [face for row in rows if (face := _row_to_face(row, width, height)) is not None]
        faces.sort(key=lambda face: face.score, reverse=True)
        return faces


def _row_to_face(row: NDArray[np.float32], width: int, height: int) -> Face | None:
    """
    Turn one YuNet row into a :class:`Face`, its box clamped to the frame.

    Landmarks are kept as YuNet returned them, even outside the frame, so the
    row can be rebuilt for alignment. Returns ``None`` if the clamped box is empty.
    """
    x, y, w, h = (float(v) for v in row[0:4])
    left = max(0, int(round(x)))
    top = max(0, int(round(y)))
    right = min(width, int(round(x + w)))
    bottom = min(height, int(round(y + h)))
    if right <= left or bottom <= top:
        return None

    return Face(
        bbox=(left, top, right - left, bottom - top),
        landmarks=np.asarray(row[4:14], dtype=np.float32).reshape(len(YUNET_LANDMARKS), 2),
        score=float(row[14]),
    )
