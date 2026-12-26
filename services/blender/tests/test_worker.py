"""The real Blender. Needs a Python 3.13 with bpy, for example:

uv venv --python 3.13 /tmp/blender && uv pip install --python /tmp/blender bpy==5.3.1
BLENDER_PYTHON=/tmp/blender/bin/python uv run pytest"""

import asyncio
import io
import os
import subprocess
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from blender_studio.agent import SYSTEM
from blender_studio.worker import Blender, Gone, Scene, WorkerError

PYTHON = os.environ.get("BLENDER_PYTHON")
pytestmark = pytest.mark.skipif(not PYTHON, reason="BLENDER_PYTHON isn't set")
HOUSE = '''
import bmesh
def paint(name, colour):
    m = bpy.data.materials.new(name)
    m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (*colour, 1)
    return m
bpy.ops.mesh.primitive_cube_add(location=(0, 0, 1))
walls = bpy.context.object
walls.name = "Walls"
walls.data.materials.append(paint("Plaster", (1, 0, 0)))
walls.modifiers.new("Bevel", "BEVEL")
image = bpy.data.images.new("Bricks", 8, 8)
image.pixels = [0, 0, 1, 1] * 64
m = paint("Roof", (1, 1, 1))
texture = m.node_tree.nodes.new("ShaderNodeTexImage")
texture.image = image
m.node_tree.links.new(texture.outputs[0], m.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=1.8, depth=1, location=(0, 0, 2.5))
bpy.context.object.name = "Roof"
bpy.context.object.data.materials.append(m)
bpy.ops.object.mode_set(mode="EDIT")
print("built")
'''


@pytest.fixture(scope="module")
def blender():
    server = subprocess.Popen([PYTHON, "-u", str(Path(__file__).parents[1] / "worker" / "server.py"), "--listen", "tcp://127.0.0.1:0"], stdout=subprocess.PIPE, text=True)
    yield Blender(f"tcp://127.0.0.1:{server.stdout.readline().split()[-1]}")
    server.terminate()
    server.wait(10)


def with_scene(blender, work, blend=b"", timeout=60):
    async def go():
        scene = Scene(blender, blend, timeout)
        try:
            return await work(scene) or scene.blend
        finally:
            scene.close()

    return asyncio.run(go())


@pytest.fixture(scope="module")
def house(blender):
    async def build(scene):
        assert await scene.python(HOUSE) == {"ok": True, "changed": True, "output": "built\n", "added": ["Roof", "Walls"], "removed": [], "object_count": 2}

    return with_scene(blender, build)


def colour(data, x, y):
    image = Image.open(io.BytesIO(data)).convert("RGB")
    return image.size, image.getpixel((int(image.width * x), int(image.height * y)))


def test_code(blender, house):
    async def work(scene):
        for _ in range(5):  # the file is never quite the same
            assert not (await scene.python("print(len(bpy.data.objects))"))["changed"] and not scene.changed
        failed = await scene.python("bpy.data.objects.remove(bpy.data.objects['Roof'])\nprint('gone')\nx = nothing")
        assert not failed["ok"] and failed["output"] == "gone\n" and 'File "<code>", line 3' in failed["error"] and "x = nothing" in failed["error"] and "session.py" not in failed["error"]
        assert not (await scene.python("import sys; sys.exit(1)"))["ok"]
        assert "SyntaxError" in (await scene.python("def"))["error"]
        info = (await scene.ask("info"))[0]
        assert [o["name"] for o in info["objects"]] == ["Walls", "Roof"] and info["objects"][0]["size"] == [2, 2, 2] and info["objects"][0]["modifiers"] == ["BEVEL"]
        assert (await scene.python("import os; os.write(1, b'noise'); bpy.ops.object.light_add(type='SUN')"))["added"] == ["Sun"]

    with_scene(blender, work, house)


def test_pictures(blender, house):
    async def work(scene):
        about, picture = await scene.ask("look", view="front", focus=["Walls"])
        size, (r, g, b) = colour(picture, 0.5, 0.6)
        assert size == (768, 576) and r > 100 > max(g, b) and about["lit"] is False
        r, g, b = colour((await scene.ask("look", view="top"))[1], 0.4, 0.5)[1]
        assert b > 1.5 * max(r, g)  # the texture, which was only in the memory
        assert (await scene.ask("look", view="camera", width=320, format="PNG", samples=4))[1].startswith(b"\x89PNG")  # there is no camera
        await scene.python("bpy.ops.object.camera_add(location=(0, -9, 1), rotation=(1.5708, 0, 0)); bpy.context.scene.camera = bpy.context.object\n"
                           "bpy.context.scene.render.resolution_x = 600; bpy.context.scene.render.resolution_y = 1200")
        about, picture = await scene.ask("look", view="camera", width=400, samples=4)
        assert about == {"view": "camera", "width": 200, "height": 400, "lit": False}
        info = (await scene.ask("info"))[0]
        assert info["object_count"] == 3 and info["camera"] == "Camera"  # nothing of the pictures stays
        assert "1200 CYCLES" not in (await scene.python("r = bpy.context.scene.render; print(r.resolution_y, r.engine)"))["output"]
        with pytest.raises(WorkerError, match="no object with this name: Door"):
            await scene.ask("look", view="top", focus=["Door"])

    with_scene(blender, work, house)


def test_exports(blender, house):
    async def work(scene):
        files = {kind: (await scene.ask("export", format=kind, name="My house"))[1] for kind in ("glb", "fbx", "obj", "stl", "usdz")}
        assert files["glb"].startswith(b"glTF") and b"\x89PNG" in files["glb"] and files["fbx"].startswith(b"Kaydara") and b"\x89PNG" in files["fbx"]
        names = zipfile.ZipFile(io.BytesIO(files["obj"])).namelist()
        assert {"My-house.obj", "My-house.mtl"} <= set(names) and any(n.endswith(".png") for n in names)
        for kind in ("glb", "fbx", "usdz"):
            before = (await scene.ask("info"))[0]["object_count"]
            await scene.add(kind, files[kind])
            assert (await scene.ask("info"))[0]["object_count"] > before
        with pytest.raises(WorkerError, match="can't read"):
            await scene.add("glb", b"garbage")
        with pytest.raises(WorkerError, match="can't open"):
            await scene.add("blend", b"garbage")

    with_scene(blender, work, house)

    async def nothing(scene):
        with pytest.raises(WorkerError, match="nothing in it"):
            await scene.ask("export", format="glb")

    with_scene(blender, nothing)


def test_endless_code_is_stopped(blender, house):
    async def work(scene):
        await scene.ask("info")
        scene.timeout = 3
        assert "longer than 3 seconds" in (await scene.python("while True: pass"))["error"]
        scene.timeout = 60
        assert (await scene.ask("info"))[0]["object_count"] == 2
        assert "crashed" in (await scene.python("import os; os._exit(1)"))["error"]
        assert (await scene.ask("info"))[0]["object_count"] == 2
        with pytest.raises(Gone):
            await scene.ask("python", code="import os; os._exit(1)")

    with_scene(blender, work, house)


def test_what_the_model_is_told_is_true(blender):
    """The parts of the system prompt about this version of Blender."""
    code = '''
bpy.ops.mesh.primitive_uv_sphere_add()
o = bpy.context.object
m = bpy.data.materials.new("m")
names = "Base Color, Metallic, Roughness, IOR, Alpha, Specular IOR Level, Subsurface Weight, Transmission Weight, Coat Weight, Sheen Weight, Emission Color, Emission Strength".split(", ")
[m.node_tree.nodes["Principled BSDF"].inputs[n] for n in names]
assert not hasattr(o.data, "use_auto_smooth")
o.data.shade_smooth()
bpy.ops.object.shade_smooth_by_angle()
o.keyframe_insert("location", frame=1)
o.location.x = 2
o.keyframe_insert("location", frame=20)
action = o.animation_data.action
assert not hasattr(action, "fcurves")
assert len(action.layers[0].strips[0].channelbag(action.slots[0]).fcurves) == 3
bpy.context.scene.render.engine = "BLENDER_EEVEE"
assert bpy.data.worlds.new("w").node_tree
o.data.materials.append(m)
bpy.ops.object.mode_set(mode="EDIT")
bpy.ops.uv.smart_project()
bpy.ops.object.mode_set(mode="OBJECT")
m.node_tree.links.new(m.node_tree.nodes.new("ShaderNodeTexNoise").outputs["Color"], m.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
target = m.node_tree.nodes.new("ShaderNodeTexImage")
target.image = bpy.data.images.new("baked", 64, 64)
m.node_tree.nodes.active = target
s = bpy.context.scene
s.render.engine, s.cycles.device, s.cycles.samples = "CYCLES", "CPU", 1
bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"})
target.image.pack()
print("baked", max(target.image.pixels[:]) > 0, bpy.app.version_string)
'''

    async def work(scene):
        answer = await scene.python(code)
        assert answer["ok"], answer["error"]
        assert "baked True 5.3" in answer["output"] and "Blender 5.3" in SYSTEM

    with_scene(blender, work)
