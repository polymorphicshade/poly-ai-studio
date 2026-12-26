"""One Blender with one scene. It reads requests from stdin and writes answers to stdout.

Both are two lengths, some JSON, and a file: >II, JSON, bytes. ``op`` in the JSON says which function below is meant. What a
model wrote runs in here without any limits. The container is what limits it: no network, no folders of others, no keys."""

import contextlib
import io
import json
import linecache
import math
import os
import re
import struct
import sys
import tempfile
import traceback
import zipfile
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

TEMP = Path(tempfile.mkdtemp(prefix="blender-"))
LAST = TEMP / "last.blend"  # the scene as it was after the last thing that worked
MOST_OUTPUT = 12_000        # characters
SHAPES = {"MESH", "CURVE", "SURFACE", "META", "FONT", "CURVES", "POINTCLOUD", "VOLUME", "GREASEPENCIL"}
VIEWS = {"perspective": (1, -1.4, 0.8), "front": (0, -1, 0), "back": (0, 1, 0), "left": (-1, 0, 0), "right": (1, 0, 0), "top": (0, -0.001, 1), "bottom": (0, -0.001, -1)}


class Problem(Exception):
    """Something that whoever asked can put right."""


# ---------------------------------------------------------------------------- the scene


def load(path) -> None:
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)


def pack() -> None:
    """Puts the pictures into the scene, so that its file needs no others."""
    for image in bpy.data.images:  # pixels that code has set are lost otherwise
        if image.type in ("IMAGE", "UV_TEST", "MULTILAYER") and image.has_data and (image.is_dirty or not image.packed_file):
            with contextlib.suppress(RuntimeError):
                image.pack()


def keep(path=LAST) -> None:
    pack()
    bpy.ops.wm.save_as_mainfile(filepath=str(path), check_existing=False, copy=True, compress=False)


def back() -> None:
    """The scene as it was after the last thing that worked."""
    load(LAST)
    keep()  # loading sets a few things that weren't in the file, which would look like a change the next time


def blocks(blend: bytes) -> list[tuple]:
    """The parts of a .blend file: kind, structure, count, address and content."""
    place, out = int(blend[7:9]), []
    while not out or out[-1][0] != b"ENDB":
        kind, structure, address, size, count = struct.unpack_from("<4siQqq", blend, place)
        out.append((kind, structure, count, address, blend[place + 32:place + 32 + size]))
        place += 32 + size
    return out


def without_addresses(content: bytes, named, numbers, near):
    """What a part says, with the names of things it refers to by their number, and all other addresses gone."""
    words = np.frombuffer(content, np.uint64, len(content) // 8)
    at = np.minimum(np.searchsorted(named, words), len(named) - 1)
    return np.where((named[at] == words) & (words != 0), numbers[at], np.where(np.isin(words >> 24, near), 1, words)).tobytes() + content[len(content) // 8 * 8:]


def same(one: bytes, two: bytes) -> bool:
    """Whether two files have the same scene. They also contain addresses in the memory, which are different every time."""
    if one == two or len(one) != len(two):
        return one == two
    parts, known = (blocks(one), blocks(two)), []
    if [p[:3] for p in parts[0]] != [p[:3] for p in parts[1]]:
        return False
    for file in parts:
        named = sorted((p[3], i) for i, p in enumerate(file) if p[0] != b"DATA")
        near = np.unique(np.array([p[3] for p in file], np.uint64) >> 24)
        known.append((np.array([a for a, _ in named], np.uint64), np.array([i for _, i in named], np.uint64), near[near > 0]))
    return all(a[4] == b[4] or without_addresses(a[4], *known[0]) == without_addresses(b[4], *known[1]) for a, b in zip(*parts))


def as_object_mode() -> None:
    active = bpy.context.view_layer.objects.active
    if active and active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.context.view_layer.update()


def rounded(values, digits=3) -> list:
    return [round(v, digits) for v in values]


def world_bounds(objects):
    """The corners of the box around objects, with their modifiers."""
    graph = bpy.context.evaluated_depsgraph_get()
    points = []
    for o in objects:
        if o.type in SHAPES:
            seen = o.evaluated_get(graph)
            points += [seen.matrix_world @ Vector(c) for c in seen.bound_box]
        elif o.type in ("EMPTY", "ARMATURE"):
            points.append(o.matrix_world.translation.copy())
            if o.instance_collection:
                points += [o.matrix_world @ p for p in world_bounds(o.instance_collection.all_objects) or []]
    if not points:
        return None
    low, high = (Vector(f(p[i] for p in points) for i in range(3)) for f in (min, max))
    return low, high


def info(most=200) -> dict:
    scene, graph = bpy.context.scene, bpy.context.evaluated_depsgraph_get()
    objects, faces = [], 0
    for o in scene.objects:
        about = {"name": o.name, "type": o.type, "location": rounded(o.matrix_world.translation), "size": rounded(o.dimensions)}
        if any(abs(a) > 1e-4 for a in o.rotation_euler) and o.rotation_mode not in ("QUATERNION", "AXIS_ANGLE"):
            about["rotation_degrees"] = rounded((math.degrees(a) for a in o.rotation_euler), 1)
        if o.parent:
            about["parent"] = o.parent.name
        if materials := [s.material.name for s in o.material_slots if s.material]:
            about["materials"] = materials
        if o.modifiers:
            about["modifiers"] = [m.type for m in o.modifiers]
        if o.animation_data and o.animation_data.action:
            about["animated"] = True
        if o.hide_render:
            about["hidden"] = True
        if o.type == "MESH":
            mesh = o.evaluated_get(graph).data
            about["faces"] = len(mesh.polygons) if mesh else 0
            faces += about["faces"]
        objects.append(about)
    out = {"objects": objects[:most], "object_count": len(objects), "face_count": faces, "camera": scene.camera.name if scene.camera else None,
           "frames": [scene.frame_start, scene.frame_end], "fps": scene.render.fps, "blender": bpy.app.version_string}
    if len(objects) > most:
        out["left_out"] = len(objects) - most
    return out


# ---------------------------------------------------------------------------- requests


def set_up() -> None:
    """What an empty scene needs."""
    scene = bpy.context.scene
    scene.world = bpy.data.worlds.new("World")
    scene.render.resolution_x, scene.render.resolution_y = 1280, 960


def open_scene(request, data):
    if data:
        file = TEMP / "given.blend"
        file.write_bytes(data)
        try:
            load(file)
        except RuntimeError as e:
            raise Problem(f"Blender can't open this file: {str(e).strip()}") from e
        file.unlink()
    else:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        set_up()
    as_object_mode()
    keep()
    back()
    return info(), b""


def short(text: str) -> str:
    half = MOST_OUTPUT // 2
    return text if len(text) <= MOST_OUTPUT else f"{text[:half]}\n… {len(text) - 2 * half} characters left out …\n{text[-half:]}"


def run(code: str, then=lambda: None) -> tuple[str, str | None]:
    """What it printed, and the traceback if it failed. ``then`` is part of what can fail."""
    name, output, failed = "<code>", io.StringIO(), None
    linecache.cache[name] = (len(code), None, code.splitlines(keepends=True), name)  # so that tracebacks show its lines
    try:
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            exec(compile(code, name, "exec"), {"__name__": "__main__", "bpy": bpy})
        then()
    except BaseException as e:
        trace = traceback.TracebackException.from_exception(e)
        trace.stack = traceback.StackSummary.from_list([f for f in trace.stack if f.filename != __file__])
        failed = short("".join(trace.format()).strip())
    return short(output.getvalue()), failed


def names() -> set[str]:
    return {o.name for o in bpy.context.scene.objects}


def worked(output: str, changed: bool, before: set[str]) -> dict:
    after = names()
    return {"ok": True, "changed": changed, "output": output, "added": sorted(after - before)[:100], "removed": sorted(before - after)[:100], "object_count": len(after)}


def python(request, data):
    """Runs code. If it fails, the scene is as it was before. ``changed``: whether it did anything to the scene."""
    before, last = names(), LAST.read_bytes()

    def then():
        as_object_mode()
        keep()

    output, failed = run(request["code"], then)
    if failed:
        back()
        return {"ok": False, "output": output, "error": failed}, b""
    return worked(output, not same(last, LAST.read_bytes()), before), b""


def look(request, data):
    """A picture of the scene, as JPEG or PNG. ``view``: camera, or one of VIEWS. ``focus``: names of objects to look at."""
    scene, render = bpy.context.scene, bpy.context.scene.render
    view, width = request.get("view") or "camera", request.get("width", 768)
    focus = [scene.objects.get(n) for n in request.get("focus") or []]
    if None in focus:
        raise Problem(f"There is no object with this name: {', '.join(n for n in request['focus'] if n not in scene.objects)}")
    if request.get("frame") is not None:
        scene.frame_set(int(request["frame"]))
    if focus or view == "camera" and not scene.camera:
        view = "perspective" if view == "camera" else view
    shown = [o for o in scene.objects if not o.hide_render]
    try:
        if view == "camera":
            longest = max(render.resolution_x, render.resolution_y)
            size = [max(16, round(n * width / longest)) for n in (render.resolution_x, render.resolution_y)]
        else:
            size = [width, width * 3 // 4]
            box = world_bounds([*focus, *(c for o in focus for c in o.children_recursive)] or shown)
            low, high = box or (Vector((-1, -1, -1)), Vector((1, 1, 1)))
            center, radius = (low + high) / 2, max((high - low).length / 2, 0.01)
            corners = [Vector((x, y, z)) - center for x in (low.x, high.x) for y in (low.y, high.y) for z in (low.z, high.z)]
            camera = bpy.data.objects.new("look", bpy.data.cameras.new("look"))
            scene.collection.objects.link(camera)
            direction = Vector(VIEWS[view]).normalized()
            turn = direction.to_track_quat("Z", "Y")
            across, up = turn @ Vector((1, 0, 0)), turn @ Vector((0, 1, 0))
            half = math.tan(camera.data.angle / 2) * 0.92  # with some room at the edges
            distance = max(radius / 100, *(c.dot(direction) + max(abs(c.dot(across)), abs(c.dot(up)) / 0.75) / half for c in corners))
            camera.location = center + direction * distance
            camera.rotation_euler = turn.to_euler()
            camera.data.clip_start, camera.data.clip_end = distance / 1000, distance + max(radius, (high - low).length) * 100
            scene.camera = camera
        lit = any(o.type == "LIGHT" for o in shown) or any(emits(m) for m in bpy.data.materials) or sky(scene.world)
        if not lit:  # otherwise there would be nothing to see
            sun = bpy.data.objects.new("look", bpy.data.lights.new("look", "SUN"))
            sun.data.energy, sun.rotation_euler = 3, (0.7, 0.2, 0.6)
            scene.collection.objects.link(sun)
            world = bpy.data.worlds.new("look")
            world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.5, 0.55, 0.6, 1)
            scene.world = world
        file = TEMP / "look"
        render.engine, scene.cycles.device = "CYCLES", "CPU"
        scene.cycles.samples, scene.cycles.use_denoising, scene.cycles.time_limit = request.get("samples", 24), True, request.get("seconds", 60)
        render.resolution_x, render.resolution_y, render.resolution_percentage = *size, 100
        render.use_border = render.use_compositing = render.use_sequencer = render.use_file_extension = False
        render.filepath, output = str(file), render.image_settings
        output.media_type = "IMAGE"
        output.file_format, output.color_mode, output.quality = request.get("format", "JPEG"), "RGB", 88
        bpy.ops.render.render(write_still=True)
        picture = file.read_bytes()
        file.unlink()
        return {"view": view, "width": size[0], "height": size[1], "lit": lit}, picture
    finally:
        back()


def emits(material) -> bool:
    nodes = material.node_tree.nodes if material.node_tree and material.users else []
    return any(n.type == "EMISSION" or n.type == "BSDF_PRINCIPLED" and n.inputs["Emission Strength"].default_value > 0 for n in nodes)


def sky(world) -> bool:
    """Whether the surroundings give light."""
    if not world or not world.node_tree:
        return False
    for node in world.node_tree.nodes:
        if node.type == "BACKGROUND" and node.inputs["Strength"].default_value > 0:
            if node.inputs["Color"].is_linked or max(node.inputs["Color"].default_value[:3]) > 0.1:
                return True
    return False


def save(request, data):
    return info(), LAST.read_bytes()


# ---------------------------------------------------------------------------- files


def textures_to(folder: Path) -> None:
    """Writes the pictures to files of their own, for the exporters that only know those."""
    for i, image in enumerate(im for im in bpy.data.images if im.users and im.has_data and im.type in ("IMAGE", "UV_TEST")):
        file = folder / f"{re.sub(r'[^\w-]+', '-', Path(image.name).stem).strip('-') or 'texture'}-{i + 1}.png"
        with contextlib.suppress(RuntimeError):
            folder.mkdir(exist_ok=True)
            image.file_format = "PNG"
            image.save(filepath=str(file))
            if image.packed_file:
                image.unpack(method="REMOVE")
            image.source, image.filepath = "FILE", str(file)


def export(request, data):
    """The scene for other programs. More than one file: in a ZIP."""
    kind, name = request["format"], re.sub(r"[^\w-]+", "-", request.get("name") or "scene").strip("-") or "scene"
    folder = Path(tempfile.mkdtemp(dir=TEMP))
    file = str(folder / f"{name}.{'glb' if kind == 'glb' else kind}")
    if not any(o.type in SHAPES or o.type in ("EMPTY", "ARMATURE") for o in bpy.context.scene.objects):
        raise Problem("The scene has nothing in it yet")
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        if kind == "glb":  # Godot, Unreal, web pages
            bpy.ops.export_scene.gltf(filepath=file, export_format="GLB", export_apply=True, export_cameras=True, export_lights=True)
        elif kind == "fbx":  # Unity: metres, y up, and no turned or scaled objects
            textures_to(TEMP / "textures")
            bpy.ops.export_scene.fbx(filepath=file, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y", bake_space_transform=True, use_mesh_modifiers=True,
                                     object_types={"EMPTY", "ARMATURE", "MESH", "OTHER"}, add_leaf_bones=False, path_mode="COPY", embed_textures=True)
        elif kind == "obj":
            textures_to(TEMP / "textures")
            bpy.ops.wm.obj_export(filepath=file, apply_modifiers=True, export_materials=True, export_pbr_extensions=True, path_mode="COPY")
        elif kind == "stl":  # for 3D printers, which count in millimetres
            bpy.ops.wm.stl_export(filepath=file, apply_modifiers=True, global_scale=1000)
        elif kind == "usdz":
            bpy.ops.wm.usd_export(filepath=file)
        else:
            raise Problem(f"Unknown format: {kind}")
    files = [f for f in sorted(folder.rglob("*")) if f.is_file()]
    if not files:
        raise Problem("Blender wrote nothing: this format may not know what is in the scene")
    if len(files) == 1:
        return {"name": files[0].name}, files[0].read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(f, f.relative_to(folder).as_posix())
    return {"name": f"{name}-{kind}.zip"}, out.getvalue()


def read_in(kind: str, data: bytes) -> list[str]:
    """Puts a model of another program into the scene, and returns the names of its objects."""
    file = TEMP / f"given.{kind}"
    file.write_bytes(data)
    before = names()
    read = {"glb": bpy.ops.import_scene.gltf, "fbx": bpy.ops.wm.fbx_import, "obj": bpy.ops.wm.obj_import, "stl": bpy.ops.wm.stl_import,
            "ply": bpy.ops.wm.ply_import, "usdz": bpy.ops.wm.usd_import}
    if kind not in read:
        raise Problem(f"Unknown format: {kind}")
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            read[kind](filepath=str(file))
        as_object_mode()
        added = sorted(names() - before)
        if not added:
            raise Problem("There is nothing in this file that Blender can use")
        pack()
        return added
    except Exception as e:
        raise e if isinstance(e, Problem) else Problem(f"Blender can't read this file: {str(e).strip()}") from e
    finally:
        file.unlink()


def add_file(request, data):
    try:
        added = read_in(request["format"], data)
        keep()
    except Problem:
        back()
        raise
    return {"added": added}, b""


OPS = {"open": open_scene, "python": python, "look": look, "info": lambda r, d: (info(most=r.get("most", 200)), b""), "save": save, "export": export, "add": add_file}


# ---------------------------------------------------------------------------- the connection


def main() -> None:
    # Blender and its libraries write to the real stdout, whatever Python says: they get stderr instead.
    source, sink = sys.stdin.buffer, os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    if sys.platform == "win32":
        import msvcrt
        msvcrt.setmode(sink.fileno(), os.O_BINARY)
    while len(head := source.read(8)) == 8:
        lengths = struct.unpack(">II", head)
        request, data = json.loads(source.read(lengths[0])), source.read(lengths[1])
        try:
            answer, file = OPS[request["op"]](request, data)
        except Problem as e:
            answer, file = {"problem": str(e)}, b""
        except Exception as e:
            traceback.print_exc()
            answer, file = {"problem": f"Blender: {str(e).strip() or type(e).__name__}"}, b""
        text = json.dumps(answer).encode()
        sink.write(struct.pack(">II", len(text), len(file)) + text)
        sink.write(file)
        sink.flush()


if __name__ == "__main__":
    main()
