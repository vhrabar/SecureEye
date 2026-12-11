"""
SFace face recognition (``cv2.FaceRecognizerSF``) behind the :class:`Recognizer` seam.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from ..interfaces import Embedding, Face, Frame, Metric, Recognizer
from .yunet import to_bgr, to_yunet_row

#: Embedding space of the ``face_recognition_sface_2021dec.onnx`` model.
SFACE_MODEL_ID = "sface-2021dec"

#: Length of an SFace feature vector.
SFACE_DIM = 128


class SFaceRecognizer(Recognizer):
    """
    SFace recognition: aligns a YuNet face to 112x112 and embeds it.

    Embeddings are L2-normalized, so two of them compare by dot product
    (cosine similarity): higher is closer.
    """

    def __init__(self, model_path: str | Path, model_id: str = SFACE_MODEL_ID) -> None:
        """
        :param model_path: the SFace ``.onnx`` file
        :param model_id: the embedding space to tag templates with, from
            ``[recognition] model_id``
        """
        self._model = cv2.FaceRecognizerSF.create(str(model_path), "")
        self._model_id = model_id

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def dim(self) -> int:
        return SFACE_DIM

    @property
    def metric(self) -> Metric:
        return "similarity"

    def embed(self, frame: Frame, face: Face) -> Embedding:
        """
        Align ``face`` by its 5 YuNet landmarks and return its normalized feature.

        :raises ValueError: if ``face`` does not carry the 5 YuNet landmarks,
            or the model returns a feature of the wrong length
        """
        aligned = self._model.alignCrop(to_bgr(frame), to_yunet_row(face).reshape(1, -1))
        feature = np.asarray(self._model.feature(aligned), dtype=np.float32).ravel()
        if feature.shape[0] != SFACE_DIM:
            raise ValueError(f"SFace returned {feature.shape[0]} values, expected {SFACE_DIM}")
        return Embedding.normalized(feature, self._model_id)
