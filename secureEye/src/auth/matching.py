"""Face matching helpers for both distance and similarity metrics."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from .interfaces import Metric


def best_match(
    known_encodings: NDArray[np.float32],
    face_encoding: NDArray[np.float32],
    metric: Metric = "distance",
) -> tuple[int, float]:
    """
    Return ``(best_index, score)`` for the closest known encoding.

    For ``"distance"`` the score is the L2 distance and the best row has the
    smallest one. For ``"similarity"`` the score is the dot product, and the
    best row has the largest one.
    """
    if metric == "distance":
        scores = np.linalg.norm(known_encodings - face_encoding, axis=1)
        match_index = int(np.argmin(scores))
    elif metric == "similarity":
        scores = known_encodings @ face_encoding
        match_index = int(np.argmax(scores))
    else:
        raise ValueError(f"unknown metric: {metric!r}")
    return match_index, float(scores[match_index])


def is_match(score: float, threshold: float, metric: Metric = "distance") -> bool:
    """
    Return whether a score is accepted as a positive match.

    For ``"distance"`` the score must be strictly above zero and below the
    threshold. For ``"similarity"`` it must reach the threshold.
    """
    if metric == "distance":
        return 0.0 < score < threshold
    if metric == "similarity":
        return score >= threshold
    raise ValueError(f"unknown metric: {metric!r}")
