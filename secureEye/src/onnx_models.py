"""
The ONNX models the onnx pipeline loads, pinned by opencv_zoo commit and sha256.
"""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional
from urllib.request import urlopen

import paths_factory

#: opencv_zoo commit the checksums below were taken from.
OPENCV_ZOO_COMMIT = "48b10fa505aeb51fbd127fc60a5c660040e823b7"

_BASE_URL = (
    f"https://media.githubusercontent.com/media/opencv/opencv_zoo/{OPENCV_ZOO_COMMIT}/models/"
)
_CHUNK = 1 << 16
_TIMEOUT = 60


@dataclass(frozen=True)
class ModelFile:
    name: str
    zoo_dir: str
    sha256: str

    @property
    def url(self) -> str:
        return _BASE_URL + self.zoo_dir + "/" + self.name


# Same order as paths_factory.onnx_models
FILES = (
    ModelFile(
        "face_detection_yunet_2023mar.onnx",
        "face_detection_yunet",
        "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    ModelFile(
        "face_recognition_sface_2021dec.onnx",
        "face_recognition_sface",
        "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
)


class FetchError(RuntimeError):
    """A model could not be downloaded or did not match its checksum."""


def models_dir() -> Path:
    return Path(paths_factory.onnx_models_dir_path())


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def missing(directory: Optional[Path] = None) -> list[str]:
    """Names of the models that are not in ``directory`` (default: the models directory)."""
    directory = models_dir() if directory is None else directory
    return [f.name for f in FILES if not (directory / f.name).is_file()]


def corrupt(directory: Optional[Path] = None) -> list[str]:
    """Names of the models in ``directory`` whose sha256 does not match the pinned one."""
    directory = models_dir() if directory is None else directory
    return [
        f.name
        for f in FILES
        if (directory / f.name).is_file() and _sha256(directory / f.name) != f.sha256
    ]


def _download(model: ModelFile, directory: Path) -> None:
    digest = hashlib.sha256()

    # Download next to the target so the rename is atomic and a broken download
    # never leaves a half written model behind.
    fd, tmp_name = tempfile.mkstemp(prefix="." + model.name + ".", dir=directory)
    try:
        with os.fdopen(fd, "wb") as out, urlopen(model.url, timeout=_TIMEOUT) as response:
            while chunk := response.read(_CHUNK):
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != model.sha256:
            raise FetchError(f"{model.name}: checksum mismatch")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, directory / model.name)
    except FetchError:
        os.unlink(tmp_name)
        raise
    except Exception as exc:
        os.unlink(tmp_name)
        raise FetchError(f"{model.name}: {exc}") from exc


def fetch(
    directory: Optional[Path] = None, progress: Optional[Callable[[str], None]] = None
) -> list[str]:
    """
    Download the models missing from ``directory``.

    :return: the names that were fetched
    :raises FetchError: if a download fails or does not match its checksum
    """
    directory = models_dir() if directory is None else directory
    directory.mkdir(mode=0o755, parents=True, exist_ok=True)

    wanted = set(missing(directory))
    fetched = []
    for model in FILES:
        if model.name not in wanted:
            continue
        if progress is not None:
            progress(model.name)
        _download(model, directory)
        fetched.append(model.name)
    return fetched
