import os
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path, PurePath
from types import SimpleNamespace

_PATH_NAMES = (
    "config_dir",
    "dlib_data_dir",
    "user_models_dir",
    "log_path",
    "data_dir",
    "onnx_models_dir",
)

# Development escape hatch: point the runtime at a sandbox instead of the
_ENV_OVERRIDES = {
    "config_dir": "SECUREEYE_CONFIG_DIR",
    "dlib_data_dir": "SECUREEYE_DLIB_DATA_DIR",
    "user_models_dir": "SECUREEYE_MODELS_DIR",
    "log_path": "SECUREEYE_LOG_PATH",
    "data_dir": "SECUREEYE_DATA_DIR",
    "onnx_models_dir": "SECUREEYE_ONNX_MODELS_DIR",
}


def _load_generated_paths_module():
    generated = Path(__file__).resolve().with_name("paths.py")
    if not generated.is_file():
        return None

    spec = spec_from_file_location("secureeye_generated_paths", generated)
    if spec is None or spec.loader is None:
        return None

    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _default_paths():
    # Source checkout defaults used when Meson-generated `paths.py` is unavailable.
    src_dir = Path(__file__).resolve().parent
    return SimpleNamespace(
        config_dir=src_dir,
        dlib_data_dir=src_dir / "dlib-data",
        user_models_dir=src_dir / "models",
        log_path=src_dir,
        data_dir=src_dir,
        onnx_models_dir=src_dir / "onnx-models",
    )


def _apply_env_overrides(resolved):
    values = {name: getattr(resolved, name) for name in _PATH_NAMES}
    for name, env_var in _ENV_OVERRIDES.items():
        override = os.environ.get(env_var)
        if override:
            values[name] = PurePath(override)
    return SimpleNamespace(**values)


paths = _apply_env_overrides(_load_generated_paths_module() or _default_paths())

models = [
    "shape_predictor_5_face_landmarks.dat",
    "mmod_human_face_detector.dat",
    "dlib_face_recognition_resnet_model_v1.dat",
]


def dlib_data_dir_path() -> str:
    return str(paths.dlib_data_dir)


def shape_predictor_5_face_landmarks_path() -> str:
    return str(paths.dlib_data_dir / models[0])


def mmod_human_face_detector_path() -> str:
    return str(paths.dlib_data_dir / models[1])


def dlib_face_recognition_resnet_model_v1_path() -> str:
    return str(paths.dlib_data_dir / models[2])


#: Bundled ONNX models, in the order the onnx pipeline loads them.
onnx_models = [
    "face_detection_yunet_2023mar.onnx",
    "face_recognition_sface_2021dec.onnx",
]


def onnx_models_dir_path() -> str:
    return str(paths.onnx_models_dir)


def yunet_model_path() -> str:
    return str(paths.onnx_models_dir / onnx_models[0])


def sface_model_path() -> str:
    return str(paths.onnx_models_dir / onnx_models[1])


def user_model_path(user: str) -> str:
    return str(paths.user_models_dir / f"{user}.dat")


def config_file_path() -> str:
    return str(paths.config_dir / "config.ini")


def snapshots_dir_path() -> PurePath:
    return paths.log_path / "snapshots"


def snapshot_path(snapshot: str) -> str:
    return str(snapshots_dir_path() / snapshot)


def user_models_dir_path() -> PurePath:
    return paths.user_models_dir


def logo_path() -> str:
    return str(paths.data_dir / "logo.png")
