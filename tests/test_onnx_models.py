import builtins
import hashlib
import importlib
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SRC_DIR = str(Path(__file__).resolve().parents[1] / "secureEye" / "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

import dlib_models  # noqa: E402
import onnx_models  # noqa: E402
import paths_factory  # noqa: E402

_CONTENT = {f.name: f"fake {f.name}".encode() * 1000 for f in onnx_models.FILES}


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    directory = tmp_path / "onnx-models"
    monkeypatch.setattr(paths_factory, "onnx_models_dir_path", lambda: str(directory))
    # Checksums of the fake payloads instead of the real files
    monkeypatch.setattr(
        onnx_models,
        "FILES",
        tuple(
            onnx_models.ModelFile(f.name, f.zoo_dir, hashlib.sha256(_CONTENT[f.name]).hexdigest())
            for f in onnx_models.FILES
        ),
    )
    return directory


@pytest.fixture
def served(monkeypatch):
    """Answer each model URL with its fake payload."""
    requested = []
    payloads = {}

    def fake_urlopen(url, timeout):
        requested.append(url)
        name = url.rsplit("/", 1)[1]
        return io.BytesIO(payloads.get(name, _CONTENT[name]))

    monkeypatch.setattr(onnx_models, "urlopen", fake_urlopen)
    return SimpleNamespace(requested=requested, payloads=payloads)


def test_all_missing_on_an_empty_directory(models_dir):
    assert onnx_models.missing() == [f.name for f in onnx_models.FILES]


def test_fetch_downloads_into_the_models_dir(models_dir, served):
    fetched = onnx_models.fetch()

    assert fetched == [f.name for f in onnx_models.FILES]
    assert onnx_models.missing() == []
    assert onnx_models.corrupt() == []
    for f in onnx_models.FILES:
        path = models_dir / f.name
        assert path.read_bytes() == _CONTENT[f.name]
        assert path.stat().st_mode & 0o777 == 0o644


def test_fetch_into_an_explicit_directory(models_dir, served, tmp_path):
    target = tmp_path / "staging"

    onnx_models.fetch(target)

    assert onnx_models.missing(target) == []
    assert not models_dir.exists()


def test_urls_are_pinned_to_the_zoo_commit(models_dir, served):
    onnx_models.fetch()

    prefix = (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
        f"{onnx_models.OPENCV_ZOO_COMMIT}/models/"
    )
    assert served.requested == [prefix + f.zoo_dir + "/" + f.name for f in onnx_models.FILES]


def test_fetch_only_downloads_what_is_missing(models_dir, served):
    models_dir.mkdir()
    present = onnx_models.FILES[0].name
    (models_dir / present).write_bytes(_CONTENT[present])

    fetched = onnx_models.fetch()

    assert present not in fetched
    assert len(served.requested) == len(onnx_models.FILES) - 1


def test_checksum_mismatch_leaves_nothing_behind(models_dir, served):
    served.payloads[onnx_models.FILES[0].name] = b"version https://git-lfs.github.com/spec/v1"

    with pytest.raises(onnx_models.FetchError, match="checksum"):
        onnx_models.fetch()

    assert list(models_dir.iterdir()) == []


def test_corrupt_reports_files_that_do_not_match(models_dir):
    models_dir.mkdir()
    good, bad = onnx_models.FILES
    (models_dir / good.name).write_bytes(_CONTENT[good.name])
    (models_dir / bad.name).write_bytes(b"tampered")

    assert onnx_models.corrupt() == [bad.name]


def test_network_error_is_a_fetch_error(models_dir, monkeypatch):
    def broken(url, timeout):
        raise OSError("no route to host")

    monkeypatch.setattr(onnx_models, "urlopen", broken)

    with pytest.raises(onnx_models.FetchError, match="no route to host"):
        onnx_models.fetch()


def test_model_list_matches_the_paths_factory_names():
    # The onnx pipeline loads through paths_factory; both lists must name the same files.
    assert [f.name for f in onnx_models.FILES] == paths_factory.onnx_models
    assert all(len(f.sha256) == 64 for f in onnx_models.FILES)
    assert paths_factory.yunet_model_path().endswith(paths_factory.onnx_models[0])
    assert paths_factory.sface_model_path().endswith(paths_factory.onnx_models[1])


def test_onnx_models_dir_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("SECUREEYE_ONNX_MODELS_DIR", str(tmp_path))
    resolved = paths_factory._apply_env_overrides(paths_factory._default_paths())
    assert str(resolved.onnx_models_dir) == str(tmp_path)


@pytest.mark.skipif(
    onnx_models.missing() != [], reason="ONNX models not fetched (secureEye fetch-models)"
)
def test_installed_models_match_their_checksums():
    assert onnx_models.corrupt() == []


def test_models_dir_resolves_from_paths_factory():
    assert str(onnx_models.models_dir()) == os.fspath(paths_factory.onnx_models_dir_path())


def _run_fetch_command(monkeypatch, json_mode):
    # The dlib files are already in place: these tests are about the ONNX models.
    monkeypatch.setattr(dlib_models, "missing", lambda: [])
    args = SimpleNamespace(arguments=[], y=True, plain=False, json=json_mode)
    monkeypatch.setattr(builtins, "secureEye_args", args, raising=False)
    monkeypatch.setattr(builtins, "secureEye_user", "alice", raising=False)
    sys.modules.pop("cli.fetch_models", None)
    importlib.import_module("cli.fetch_models")


def test_cli_json_reports_fetched_models(models_dir, served, monkeypatch, capsys):
    _run_fetch_command(monkeypatch, json_mode=True)

    reply = json.loads(capsys.readouterr().out)
    assert reply["ok"] is True
    assert reply["data"]["fetched"] == []
    assert reply["data"]["onnx"] == {
        "fetched": [f.name for f in onnx_models.FILES],
        "directory": str(models_dir),
    }


def test_cli_json_when_models_present(models_dir, served, monkeypatch, capsys):
    onnx_models.fetch()
    served.requested.clear()

    _run_fetch_command(monkeypatch, json_mode=True)

    reply = json.loads(capsys.readouterr().out)
    assert reply["data"]["onnx"] == {"fetched": [], "directory": str(models_dir)}
    assert served.requested == []


def test_cli_json_reports_failure(models_dir, served, monkeypatch, capsys):
    served.payloads[onnx_models.FILES[0].name] = b"tampered"

    with pytest.raises(SystemExit) as exit_info:
        _run_fetch_command(monkeypatch, json_mode=True)

    assert exit_info.value.code == 1
    reply = json.loads(capsys.readouterr().out)
    assert reply["ok"] is False
    assert reply["error"]["code"] == "fetch_failed"
    assert "ONNX" in reply["error"]["message"]


def test_cli_human_output_names_the_models(models_dir, served, monkeypatch, capsys):
    _run_fetch_command(monkeypatch, json_mode=False)

    out = capsys.readouterr().out
    assert f"Downloading the ONNX models to {models_dir}" in out
    for f in onnx_models.FILES:
        assert "  " + f.name in out
