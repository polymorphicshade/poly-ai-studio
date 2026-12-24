import importlib.metadata

import pytest

from modules import bundled_extensions, launch_utils


@pytest.mark.parametrize("installed, expected", [
    ("3.20.0", "protobuf<5,>=4.25.3"),
    ("4.25.9", None),
    ("7.37.1", "protobuf<5,>=4.25.3"),
])
def test_unmet_protobuf(monkeypatch, installed, expected):
    monkeypatch.setattr(importlib.metadata, "requires", lambda name: ["numpy<2", "protobuf<5,>=4.25.3"])
    monkeypatch.setattr(importlib.metadata, "version", lambda name: installed)

    assert bundled_extensions.unmet_protobuf() == expected


def test_unmet_protobuf_without_mediapipe(monkeypatch):
    def requires(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "requires", requires)

    assert bundled_extensions.unmet_protobuf() is None


def test_start_keeps_the_protobuf_mediapipe_needs(monkeypatch, tmp_path):
    """launch.py reinstalls the webui's requirements when one isn't met, which would downgrade protobuf."""
    with open(launch_utils.script_path + "/requirements_versions.txt", encoding="utf8") as file:
        lines = [line for line in file if line.startswith("protobuf")]
    assert lines

    requirements = tmp_path / "requirements.txt"
    requirements.write_text("".join(lines), encoding="utf8")
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "4.25.9")

    assert launch_utils.requirements_met(str(requirements))
