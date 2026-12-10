import math
import sys
from pathlib import Path

import numpy as np
import pytest

SRC_DIR = str(Path(__file__).resolve().parents[2] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from auth.matching import best_match, is_match  # noqa: E402


KNOWN = np.array([[0.0, 0.0], [3.0, 4.0], [1.0, 0.0]], np.float32)


def test_distance_picks_the_smallest_l2_distance():
    index, score = best_match(KNOWN, np.array([0.9, 0.0], np.float32), "distance")

    assert index == 2
    assert score == pytest.approx(0.1)


def test_similarity_picks_the_largest_dot_product():
    unit = np.array([[1.0, 0.0], [0.0, 1.0], [0.6, 0.8]], np.float32)

    index, score = best_match(unit, np.array([0.6, 0.8], np.float32), "similarity")

    assert index == 2
    assert score == pytest.approx(1.0)


def test_default_metric_is_distance():
    assert best_match(KNOWN, np.array([0.9, 0.0], np.float32)) == best_match(
        KNOWN, np.array([0.9, 0.0], np.float32), "distance"
    )


def test_distance_match_needs_a_positive_distance_below_threshold():
    assert is_match(0.2, 0.35, "distance")
    assert not is_match(0.35, 0.35, "distance")
    assert not is_match(0.0, 0.35, "distance")


def test_similarity_match_needs_a_score_at_or_above_threshold():
    assert is_match(0.5, 0.363, "similarity")
    assert is_match(0.363, 0.363, "similarity")
    assert not is_match(0.36, 0.363, "similarity")


def test_similarity_match_does_not_apply_the_distance_zero_rule():
    # Zero is a valid similarity, so it matches once the threshold allows it.
    assert is_match(0.0, 0.0, "similarity")
    assert not is_match(0.0, 0.1, "similarity")


def test_unknown_metric_is_rejected():
    with pytest.raises(ValueError, match="cosine"):
        best_match(KNOWN, np.zeros(2, np.float32), "cosine")
    with pytest.raises(ValueError, match="cosine"):
        is_match(0.1, 0.2, "cosine")


def test_distance_infinity_is_never_a_match():
    assert not is_match(math.inf, 0.35, "distance")
