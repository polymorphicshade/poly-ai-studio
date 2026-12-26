"""The real Blender with a window, and a model's requests in it. Needs Blender itself, and a screen, for example:

BLENDER_APP=~/blender-5.3.1-linux-x64/blender xvfb-run uv run pytest tests/test_live.py"""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from blender_studio.desktop import Desktop
from blender_studio.worker import Closed, Gone, WorkerError

APP = os.environ.get("BLENDER_APP")
pytestmark = pytest.mark.skipif(not APP, reason="BLENDER_APP isn't set")


@pytest.fixture(scope="module")
def bridge(tmp_path_factory):
    folder = tmp_path_factory.mktemp("live")
    command = [sys.executable, "-u", str(Path(__file__).parents[1] / "worker" / "desktop.py"), "--listen", "tcp://127.0.0.1:0", "--scenes", str(folder / "scenes"),
               "--", APP, "--no-window-focus", "--window-geometry", "60", "60", "1000", "700"]
    server = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=os.environ | {"BLENDER_USER_RESOURCES": str(folder / "user")})
    yield f"tcp://127.0.0.1:{server.stdout.readline().split()[-1]}", folder / "scenes"
    server.terminate()
    server.wait(10)


def used(bridge, work):
    async def go():
        desktop = Desktop(bridge[0], "")
        try:
            await work(desktop)
        finally:
            await desktop.close()

    asyncio.run(go())


async def run(desktop, code, title="Do it", timeout=30):
    return (await desktop.ask("python", timeout=timeout, code=code, title=title))[0]


async def by_hand(desktop, code):
    """Like something that the user does: later, and not as the model's code."""
    await run(desktop, f"bpy.app.timers.register(lambda: exec({code!r}), first_interval=0.2)")
    answer = (await desktop.ask("save"))[0]
    await desktop.ask("versioned", version="before", edits=answer["edits"])
    assert not (await desktop.state())["touched"]
    await asyncio.sleep(0.6)
    return await desktop.state()


async def names(desktop):
    return [o["name"] for o in (await desktop.ask("info"))[0]["objects"]]


def test_a_shared_scene(bridge):
    async def work(desktop):
        assert not (await desktop.state())["running"]
        with pytest.raises(Closed):
            await run(desktop, "1")
        await desktop.open("house", "", b"")
        state = await desktop.state()
        assert state["running"] and state["project"] == "house" and not state["touched"]

        assert (await run(desktop, "print(1 + 1)")) == {"ok": True, "changed": False, "output": "2\n", "added": [], "removed": [], "object_count": 0}
        built = await run(desktop, "bpy.ops.mesh.primitive_cube_add()\nm = bpy.data.materials.new('Red')\nbpy.context.object.data.materials.append(m)")
        assert built["changed"] and built["added"] == ["Cube"] and (await desktop.state())["touched"]
        failed = await run(desktop, "bpy.ops.mesh.primitive_cone_add()\nbpy.data.objects['Cube'].location.x = 5\nnothing")
        assert not failed["ok"] and "NameError" in failed["error"] and await names(desktop) == ["Cube"]
        info = (await desktop.ask("info"))[0]
        assert info["objects"][0]["location"] == [0, 0, 0] and info["user"] == {"selected": ["Cube"], "active": "Cube", "mode": "OBJECT"}
        assert (await desktop.ask("view"))[1].startswith(b"\x89PNG")

        answer, blend = await desktop.ask("save", have=None)
        assert (await desktop.ask("save", have=answer["edits"])) == ({"edits": answer["edits"], "same": True}, b"")
        await desktop.ask("versioned", version="v1", edits=answer["edits"])
        assert (await desktop.state())["version"] == "v1" and not (await desktop.state())["touched"]
        await desktop.open("other", "v2", blend)
        assert await names(desktop) == ["Cube"] and not (await desktop.state())["touched"] and [f.name for f in bridge[1].glob("*.blend*")] == ["other.blend"]
        with pytest.raises(WorkerError, match="can't open"):
            await desktop.open("third", "", b"garbage")
        assert (await desktop.state())["project"] == "other" and await names(desktop) == ["Cube"]

        for code in ("bpy.data.objects['Cube'].location.z = 1", "bpy.data.objects['Cube'].name = 'Box'", "bpy.context.scene.render.resolution_x = 640", "bpy.data.materials['Red'].name = 'Blue'"):
            assert (await by_hand(desktop, code))["touched"], code
        assert not (await by_hand(desktop, "bpy.context.view_layer.objects.active = None"))["touched"]
        before = (await desktop.state())["asked"]
        assert (await by_hand(desktop, "bpy.ops.wm.save_mainfile()"))["asked"] == before + 1  # Ctrl+S

    used(bridge, work)


def test_when_the_container_stops(tmp_path):
    """What was changed last isn't lost."""
    command = [sys.executable, "-u", str(Path(__file__).parents[1] / "worker" / "desktop.py"), "--listen", "tcp://127.0.0.1:0", "--scenes", str(tmp_path / "scenes"), "--", APP, "--no-window-focus"]

    def start():
        server = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, env=os.environ | {"BLENDER_USER_RESOURCES": str(tmp_path / "user")})
        return server, (f"tcp://127.0.0.1:{server.stdout.readline().split()[-1]}", tmp_path / "scenes")

    async def change(desktop):
        await desktop.open("house", "", b"")
        await run(desktop, "bpy.ops.mesh.primitive_cube_add()")
        server.terminate()
        server.wait(10)

    server, address = start()
    with pytest.raises(WorkerError):  # there is nobody left to close it
        used(address, change)
    notes, end = tmp_path / "scenes" / "open.json", time.monotonic() + 15
    while not json.loads(notes.read_text("utf-8"))["touched"]:
        assert time.monotonic() < end
        time.sleep(0.1)
    server, address = start()

    async def look(desktop):
        state = await desktop.state()
        assert state["project"] == "house" and state["touched"] and not state["running"]
        await desktop.open("again", "", (await desktop.ask("save", have=None))[1])
        assert await names(desktop) == ["Cube"]

    used(address, look)
    server.terminate()
    server.wait(10)


def test_when_something_goes_wrong(bridge):
    async def work(desktop):
        await desktop.open("house", "", b"")
        await run(desktop, "bpy.ops.mesh.primitive_cube_add()")
        with pytest.raises(Gone, match="longer than 2 seconds"):
            await run(desktop, "bpy.ops.mesh.primitive_cone_add()\nwhile True: pass", timeout=2)
        assert await names(desktop) == ["Cube"]
        with pytest.raises(WorkerError, match="crashed") as crash:
            await run(desktop, "import os; os._exit(1)", timeout=60)
        assert not isinstance(crash.value, Closed)
        assert await names(desktop) == ["Cube"] and (await desktop.state())["touched"]  # started again

        await run(desktop, "bpy.app.timers.register(lambda: bpy.ops.wm.quit_blender(), first_interval=0.1)")  # the user closes the window
        end = time.monotonic() + 15
        while (state := await desktop.state())["running"]:
            assert time.monotonic() < end
            await asyncio.sleep(0.1)
        assert state["touched"] and state["project"] == "house"
        answer, blend = await desktop.ask("save", have=None)  # it is still there
        assert blend.startswith(b"BLENDER") and not answer["same"]
        await desktop.ask("versioned", version="v1", edits=answer["edits"])
        assert not (await desktop.state())["touched"]
        await desktop.close()
        assert (await desktop.state())["project"] == "" and not list(bridge[1].glob("*.blend*"))

    used(bridge, work)
