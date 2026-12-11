from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal, TypeAlias

import numpy as np
from numpy.typing import NDArray

#: How two templates are compared: ``"distance"`` (lower is closer) or ``"similarity"`` (higher is closer).
Metric: TypeAlias = Literal["distance", "similarity"]

#: A captured video frame, colour (H, W, 3) or grayscale (H, W).
Frame: TypeAlias = NDArray[np.uint8]

#: Facial landmarks as (N, 2) image coordinates
Landmarks: TypeAlias = NDArray[np.float32]

#: A face template in some recognizer's embedding space.
Vector: TypeAlias = NDArray[np.float32]


def _no_landmarks() -> Landmarks:
    return np.empty((0, 2), dtype=np.float32)


@dataclass(frozen=True)
class Face:
    """
    One detected face: its box, optional landmarks and detector confidence.

    ``bbox`` is ``(x, y, width, height)`` in pixels.
    """

    bbox: tuple[int, int, int, int]
    landmarks: Landmarks = field(default_factory=_no_landmarks, compare=False)
    score: float = 1.0

    def __post_init__(self) -> None:
        if self.landmarks.ndim != 2 or self.landmarks.shape[1] != 2:
            raise ValueError(f"landmarks must have shape (N, 2), got {self.landmarks.shape}")

    @property
    def has_landmarks(self) -> bool:
        return self.landmarks.shape[0] > 0


@dataclass
class LivenessResult:
    passed: bool
    score: float
    detail: str = ""


@dataclass(frozen=True, eq=False)
class Embedding:
    """
    A face template, tagged with the space it lives in.

    Recognizers L2-normalize via :meth:`normalized`; only the legacy dlib
    recognizer keeps raw descriptors, which :meth:`cosine` does not expect.
    """

    vector: Vector
    model_id: str
    dim: int

    def __post_init__(self) -> None:
        if self.vector.ndim != 1:
            raise ValueError(f"embedding must be 1-D, got shape {self.vector.shape}")
        if self.vector.shape[0] != self.dim:
            raise ValueError(f"embedding has {self.vector.shape[0]} values, expected {self.dim}")

    @classmethod
    def normalized(cls, vector: NDArray[np.floating], model_id: str) -> "Embedding":
        """
        Build an :class:`Embedding` from a raw vector, L2-normalizing it.
        """
        flat = np.asarray(vector, dtype=np.float32).ravel()
        norm = float(np.linalg.norm(flat))
        if norm == 0.0:
            raise ValueError("cannot normalize a zero-length embedding")
        return cls(vector=flat / norm, model_id=model_id, dim=flat.shape[0])

    def cosine(self, other: "Embedding") -> float:
        """
        Cosine similarity in [-1, 1]
        """
        if self.model_id != other.model_id:
            raise ValueError(f"embedding space mismatch: {self.model_id} vs {other.model_id}")
        return float(np.clip(self.vector @ other.vector, -1.0, 1.0))


class Detector(ABC):
    """
    Locates faces in a frame. Does not recognize them.
    """

    #: Names of the rows of ``Face.landmarks``, in order; empty when the
    #: detector returns no landmarks. Lets consumers such as the ``nod``
    #: rubberstamp find points without knowing the backend.
    landmark_names: tuple[str, ...] = ()

    @abstractmethod
    def detect(self, frame: Frame) -> list[Face]:
        """
        Return every face found in ``frame``, strongest first.
        """


class Recognizer(ABC):
    """
    Turns a detected face into a comparable template.
    """

    @property
    @abstractmethod
    def model_id(self) -> str:
        """
        Identifier of the embedding space.
        """

    @property
    @abstractmethod
    def dim(self) -> int:
        """
        Length of the vectors produced by :meth:`embed`.
        """

    @property
    def metric(self) -> Metric:
        """
        How two templates are compared: ``"distance"`` (lower is closer, the
        default) or ``"similarity"`` (higher is closer).
        """
        return "distance"

    @abstractmethod
    def embed(self, frame: Frame, face: Face) -> Embedding:
        """
        Return a template for ``face`` as seen in ``frame``, L2-normalized
        unless the recognizer documents otherwise.
        """


class LivenessCheck(ABC):
    """
    Decides whether a detected face belongs to a live person.
    """

    @abstractmethod
    def check(self, frame: Frame, face: Face) -> LivenessResult: ...
