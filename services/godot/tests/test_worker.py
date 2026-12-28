"""The parts of the worker that need no Godot. With GODOT, the path of a Godot 4.8 with its export templates on Linux, a new game is really exported."""

import asyncio
import importlib.util
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from godot_studio.store import _fill, presets, write_into
from godot_studio.worker import Godot, WorkerError

WORKER = Path(__file__).resolve().parents[1] / "worker"
GAME = {"id": "my-game", "name": "My Game"}
spec = importlib.util.spec_from_file_location("job", WORKER / "job.py")
job = importlib.util.module_from_spec(spec)
spec.loader.exec_module(job)


def test_presets(tmp_path):
    usual, file = presets(GAME), tmp_path / "export_presets.cfg"
    for title, _ in job.PLATFORMS.values():  # into a game without any
        assert job.preset_for(tmp_path, title, usual) == title
    text = file.read_text()
    assert [f"[preset.{n}]" in text and f"[preset.{n}.options]" in text for n in range(5)] == [True] * 4 + [False] and 'identifier="studio.games.my-game"' in text
    file.write_text('[preset.0]\n\nname="Mine"\nplatform="Web"\n\n[preset.0.options]\n\nvariant/thread_support=true\n')
    assert job.preset_for(tmp_path, "Web", usual) == "Mine"
    assert "variant/thread_support=false" in file.read_text() and file.read_text().count("[preset.") == 2
    assert job.preset_for(tmp_path, "Linux", usual) == "Linux" and "[preset.1.options]" in file.read_text()


def test_what_is_wrong():
    log = 'Godot Engine v4.8\nSCRIPT ERROR: Parse Error: Expected ")"\n   at: GDScript::reload (res://a.gd:3)\nfine\nSCRIPT ERROR: Parse Error: Expected ")"\n   at: GDScript::reload (res://a.gd:3)\n'
    assert job.errors(log) == 'SCRIPT ERROR: Parse Error: Expected ")"\n   at: GDScript::reload (res://a.gd:3)' and job.errors("fine") == ""


def test_links_lead_nowhere(tmp_path):
    outside, project = tmp_path / "outside", tmp_path / "project"
    outside.mkdir(), project.mkdir()
    write_into(project, "models", "a.glb", b"1")
    write_into(project, "models", "a.glb", b"2")
    assert (project / "models" / "a.glb").read_bytes() == b"2" and len(list((project / "models").iterdir())) == 1
    write_into(project, "models", "a.glb", None), write_into(project, "models", "a.glb", None), write_into(project, "nothing", "a.glb", None)
    assert not (project / "models" / "a.glb").exists()
    try:
        (project / "away").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Windows only lets some users make links")
    with pytest.raises(OSError):
        write_into(project, "away", "a.glb", b"1")
    write_into(project, "away", "a.glb", None)
    assert not list(outside.iterdir())


@pytest.mark.skipif(sys.platform != "linux" or not os.environ.get("GODOT"), reason="needs GODOT")
def test_the_real_godot(tmp_path):
    _fill(tmp_path / "game", GAME)
    tar = tmp_path / "game.tar"
    with tarfile.open(tar, "w") as t:
        for file in (tmp_path / "game").iterdir():
            t.add(file, file.name)
    server = subprocess.Popen([sys.executable, "-u", str(WORKER / "server.py"), "--listen", "tcp://127.0.0.1:0"], stdout=subprocess.PIPE, text=True)
    try:
        godot = Godot(f"tcp://127.0.0.1:{server.stdout.readline().split()[-1]}")
        for platform, name in (("web", "index.html"), ("windows", "my-game.exe"), ("linux", "my-game.x86_64"), ("macos", "My Game.app/Contents/Info.plist")):
            made = tmp_path / platform
            asyncio.run(godot.ask("export", tar, made, 300, platform=platform, name="my-game", presets=presets(GAME)))
            assert name in zipfile.ZipFile(made).namelist()
        asyncio.run(godot.ask("picture", tar, tmp_path / "picture", 300, at=1))
        assert (tmp_path / "picture").read_bytes().startswith(b"\x89PNG")
        empty = tmp_path / "empty.tar"
        tarfile.open(empty, "w").close()
        with pytest.raises(WorkerError, match="project.godot"):
            asyncio.run(godot.ask("export", empty, tmp_path / "x", 300, platform="web", name="x", presets=presets(GAME)))
    finally:
        server.kill()
