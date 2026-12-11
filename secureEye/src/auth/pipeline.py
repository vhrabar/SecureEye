"""
Per-frame recognition: detect -> liveness -> recognize -> match.

Everything goes through the :class:`PipelineBundle` stages, so this module
never knows which backend is running.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import overload

from .detector_factory import PipelineBundle
from .interfaces import Face, Frame, LivenessResult, Metric, Recognizer
from .matching import best_match, is_match
from .template_store import Template, TemplateSet


#: ``[video] certainty`` fallback, on the config.ini scale (ten times the distance).
DEFAULT_CERTAINTY = 3.5

#: ``[recognition] threshold`` fallback: OpenCV's suggested cosine similarity for SFace.
DEFAULT_SIMILARITY_THRESHOLD = 0.363


@dataclass(frozen=True)
class Scoring:
    """
    The match threshold for a recognizer, and how its scores are reported.

    Distance recognizers (dlib, MediaPipe) use ``[video] certainty``, which
    config.ini stores at ten times the pipeline's distance; lower is closer.
    Similarity recognizers (SFace) use ``[recognition] threshold`` as is;
    higher is closer. Reported scores use the same scale as the config key.
    """

    metric: Metric
    #: Threshold in the pipeline's own units, as :class:`Pipeline` takes it.
    threshold: float
    #: Factor from pipeline units to the config.ini scale.
    scale: float

    @classmethod
    def from_config(cls, config, recognizer: Recognizer) -> Scoring:
        """
        :param config: the parsed config.ini
        :param recognizer: the recognizer whose scores are matched
        """
        if recognizer.metric == "similarity":
            threshold = config.getfloat(
                "recognition", "threshold", fallback=DEFAULT_SIMILARITY_THRESHOLD
            )
            return cls("similarity", threshold, 1.0)
        certainty = config.getfloat("video", "certainty", fallback=DEFAULT_CERTAINTY)
        return cls("distance", certainty / 10, 10.0)

    def better(self, best: float | None, score: float) -> float:
        """
        Return the closer of ``best`` and ``score``; ``best`` may be None.
        """
        if best is None:
            return score
        return min(best, score) if self.metric == "distance" else max(best, score)

    @overload
    def report(self, score: float) -> float: ...
    @overload
    def report(self, score: None) -> None: ...
    def report(self, score: float | None) -> float | None:
        """
        Return ``score`` on the config.ini scale, or None.
        """
        return None if score is None else score * self.scale

    @property
    def reported_threshold(self) -> float:
        """
        The threshold as config.ini states it.
        """
        return self.threshold * self.scale

    @property
    def score_name(self) -> str:
        """
        What a reported score is called: the config key for distances, "similarity" otherwise.
        """
        return "similarity" if self.metric == "similarity" else "certainty"


@dataclass(frozen=True)
class FaceMatch:
    """
    The outcome for one detected face.

    ``row`` / ``distance`` refer to the nearest row of ``TemplateSet.matrix``.
    ``distance`` holds the recognizer's score in ``metric``: a distance when
    ``metric == "distance"``, a similarity when ``metric == "similarity"``.
    A face that failed liveness was never embedded, so it has ``row == -1``
    and an infinite distance; it is only meaningful for ``"distance"``.
    """

    face: Face
    row: int
    distance: float
    accepted: bool
    liveness: LivenessResult | None = None
    metric: Metric = "distance"


class Pipeline:
    """
    Matches faces in frames against one user's templates.
    """

    def __init__(self, bundle: PipelineBundle, templates: TemplateSet, threshold: float) -> None:
        """
        :param bundle: the stages to run
        :param templates: the user's templates, in the recognizer's embedding space
        :param threshold: largest distance still accepted as a match
        """
        if templates.model_id != bundle.recognizer.model_id:
            raise ValueError(
                f"templates are in {templates.model_id}, "
                f"but the recognizer produces {bundle.recognizer.model_id}"
            )
        self.bundle = bundle
        self.templates = templates
        self.threshold = threshold

    def scan(self, frame: Frame, detect_frame: Frame | None = None) -> Iterator[FaceMatch]:
        """
        Detect faces and match them one by one, strongest detection first.

        Lazy, so a caller that stops at the first accepted face skips
        embedding the rest.

        :param frame: the frame faces are embedded from
        :param detect_frame: the frame to detect in, e.g. a contrast-enhanced
            grayscale copy; defaults to ``frame``
        """
        for face in self.detect(frame if detect_frame is None else detect_frame):
            yield self.match(frame, face)

    def detect(self, frame: Frame) -> list[Face]:
        """
        Detect faces without matching them, strongest detection first.

        :param frame: the frame to detect in
        """
        return list(self.bundle.detector.detect(frame))

    def match(self, frame: Frame, face: Face) -> FaceMatch:
        """
        Run liveness, embed ``face`` and compare it to the templates.
        """
        metric = self.bundle.recognizer.metric
        liveness = None
        if self.bundle.liveness is not None:
            liveness = self.bundle.liveness.check(frame, face)
            if not liveness.passed:
                worst = math.inf if metric == "distance" else -math.inf
                return FaceMatch(
                    face,
                    row=-1,
                    distance=worst,
                    accepted=False,
                    liveness=liveness,
                    metric=metric,
                )

        embedding = self.bundle.recognizer.embed(frame, face)
        row, score = best_match(self.templates.matrix, embedding.vector, metric)
        return FaceMatch(
            face,
            row=row,
            distance=score,
            accepted=is_match(score, self.threshold, metric),
            liveness=liveness,
            metric=metric,
        )

    def owner_of(self, result: FaceMatch) -> Template | None:
        """
        Return the template ``result`` was matched against, if any.
        """
        return self.templates.owner_of(result.row)
