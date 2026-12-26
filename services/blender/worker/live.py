"""Runs inside the Blender that people see, so that a model can work in the same scene: desktop.py passes the requests on.

They are the same as those of session.py, but nothing here may take the scene away from its user: what code did can be undone with
Ctrl+Z, what fails is undone, and pictures and exports are left to the Blender without a window, which gets a copy of the scene.
Everything about the scene happens in Blender's own thread, between two things that its user does."""

import contextlib
import ctypes
import json
import os
import queue
import re
import signal
import socket
import struct
import sys
import threading
import time
import traceback
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

sys.path.insert(0, str(Path(__file__).parent))
import session  # noqa: E402
from session import Problem, as_object_mode  # noqa: E402

SCENES = Path(os.environ["BLENDER_SCENES"])  # has the open scene as a file, and NOTES
NOTES = SCENES / "open.json"                 # which project it belongs to; desktop.py reads it, too
WRITE_EVERY = 60                             # seconds between saving to that file by itself
PATIENCE = 10                                # seconds to wait until the user has finished, for example, moving something
MAIN = threading.get_ident()


class Open:
    """The open scene. ``edits`` counts the changes; the other numbers say how many there were at that time."""
    project = version = file = ""
    edits = versioned = written = 0
    asked = 0           # how often the user has saved, which makes a version
    ours = False        # a save that is not the user's
    running = False     # code of the model
    leaving = False     # the container stops, or desktop.py is gone
    last_write = 0.0
    names = None        # what marks() said last


# ---------------------------------------------------------------------------- what changes


@persistent
def on_update(_, graph=None):
    """Selecting something is an update as well, but not a change."""
    if Open.running or any(u.is_updated_geometry or u.is_updated_transform or u.is_updated_shading for u in (graph.updates if graph else ())):
        Open.edits += 1


@persistent
def on_step(*_):
    Open.edits += 1


@persistent
def on_save(*_):
    if not Open.ours:
        Open.asked += 1
        Open.edits += 1


def marks() -> int:
    """What Blender doesn't report when it changes: names, what is hidden, and the settings of the scene."""
    scene, data = bpy.context.scene, bpy.data
    out = [(o.name, o.hide_render, o.hide_viewport, o.parent and o.parent.name) for o in data.objects]
    out += [[x.name for x in kind] for kind in (data.scenes, data.collections, data.materials, data.meshes, data.lights, data.cameras, data.worlds, data.images, data.actions)]
    for settings in (scene, scene.render, scene.render.image_settings, scene.view_settings, scene.unit_settings, scene.eevee, getattr(scene, "cycles", None)):
        if settings:
            simple = [q.identifier for q in settings.bl_rna.properties if q.type in ("BOOLEAN", "INT", "FLOAT", "ENUM", "STRING") and not q.is_readonly and not q.identifier.startswith(("frame_current", "use_nodes"))]
            out.append([str(getattr(settings, name)) if not getattr(settings.bl_rna.properties[name], "is_array", False) else str(list(getattr(settings, name))) for name in simple])
    return hash(repr(out))


def notice() -> None:
    """Counts the changes that only marks() shows."""
    now = marks()
    if now != Open.names:
        Open.names = now
        Open.edits += 1


def touched() -> bool:
    return Open.edits != Open.versioned


# ---------------------------------------------------------------------------- the window


def place() -> dict:
    """The largest 3D view there is. Most operators need one."""
    best = None
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D" and (best is None or area.width * area.height > best["area"].width * best["area"].height):
                best = {"window": window, "screen": window.screen, "area": area, "region": next(r for r in area.regions if r.type == "WINDOW")}
    if best:
        return best
    window = bpy.context.window_manager.windows[0]
    return {"window": window, "screen": window.screen}


def here():
    return bpy.context.temp_override(**place())


def user_is_busy() -> str:
    """Such as in the middle of moving something, which nobody else should interfere with."""
    for window in bpy.context.window_manager.windows:
        for operator in window.modal_operators:
            return operator.bl_label or operator.bl_idname
    return ""


@contextlib.contextmanager
def object_mode():
    """Operators expect it. The user gets the mode back that they were in."""
    active = bpy.context.view_layer.objects.active
    name, mode = (active.name, active.mode) if active else ("", "OBJECT")
    as_object_mode()
    yield
    now = bpy.context.view_layer.objects.active
    if mode != "OBJECT" and now and now.name == name and now.mode == "OBJECT":
        with contextlib.suppress(RuntimeError, TypeError):
            bpy.ops.object.mode_set(mode=mode)


# ---------------------------------------------------------------------------- the file


def write() -> None:
    """If this Blender ends for whatever reason, the scene goes on from here."""
    session.pack()
    Open.ours = True
    try:
        bpy.ops.wm.save_as_mainfile(filepath=Open.file, check_existing=False, compress=False)
    finally:
        Open.ours = False
    Open.written, Open.last_write = Open.edits, time.monotonic()
    note()


def note() -> None:
    part = NOTES.with_suffix(".part")
    part.write_text(json.dumps({"project": Open.project, "version": Open.version, "file": Open.file, "touched": Open.written != Open.versioned}), "utf-8")
    os.replace(part, NOTES)


# ---------------------------------------------------------------------------- requests


def status(request, data):
    notice()
    return {"project": Open.project, "version": Open.version, "touched": touched(), "asked": Open.asked, "rendering": bpy.app.is_job_running("RENDER")}, b""


def open_scene(request, data):
    """Takes the place of what is open."""
    file = SCENES / f"{re.sub(r'[^A-Za-z0-9_-]+', '-', request['project']) or 'scene'}.blend"
    window = bpy.context.window_manager.windows[0]
    if data:
        new = SCENES / "given.blend"
        new.write_bytes(data)
        try:
            with bpy.context.temp_override(window=window):
                bpy.ops.wm.open_mainfile(filepath=str(new), load_ui=False, use_scripts=False)
        except RuntimeError as e:
            raise Problem(f"Blender can't open this file: {str(e).strip()}") from e
        finally:
            new.unlink()
    else:
        with bpy.context.temp_override(window=window):
            bpy.ops.wm.read_homefile(load_ui=False, use_splash=False, use_empty=True)
        session.set_up()
    began(request["project"], request.get("version", ""), file)
    for other in SCENES.glob("*.blend*"):
        if other != file:
            other.unlink()
    return session.info(), b""


def began(project: str, version: str, file: Path) -> None:
    """A scene was opened: from now on, everything is a change."""
    as_object_mode()
    Open.project, Open.version, Open.file = project, version, str(file)
    Open.versioned = Open.edits
    write()
    with here():
        if bpy.context.area and any(o.type in session.SHAPES for o in bpy.context.scene.objects):
            with contextlib.suppress(RuntimeError):
                bpy.ops.view3d.view_all()
        bpy.ops.ed.undo_push(message="Open")
    Open.names = marks()
    Open.versioned = Open.written = Open.edits
    note()


def python(request, data):
    """Runs code. If it fails, it is undone."""
    notice()
    if Open.edits != Open.written:
        write()  # it may have to be stopped by force
    title = request.get("title") or "Code"
    with here(), object_mode():
        bpy.ops.ed.undo_push(message=f"Before: {title}")
        before, count = session.names(), Open.edits
        Open.running = True
        try:
            output, failed = session.run(request["code"], as_object_mode)
        finally:
            Open.running = False
        notice()
        changed = Open.edits != count
        if failed:
            bpy.ops.ed.undo_push(message=f"Failed: {title}")
            bpy.ops.ed.undo()
            Open.names = marks()
            return {"ok": False, "output": output, "error": failed}, b""
        if changed:
            bpy.ops.ed.undo_push(message=f"AI: {title}")
        return session.worked(output, changed, before), b""


def add_file(request, data):
    with here(), object_mode():
        bpy.ops.ed.undo_push(message="Before the file")
        try:
            added = session.read_in(request["format"], data)
        except Problem:
            bpy.ops.ed.undo_push(message="Failed")
            bpy.ops.ed.undo()
            raise
        Open.edits += 1
        bpy.ops.ed.undo_push(message="Add a file")
    return {"added": added}, b""


def info(request, data):
    active = bpy.context.view_layer.objects.active
    about = {"selected": [o.name for o in bpy.context.view_layer.objects if o.select_get()][:50], "active": active.name if active else None, "mode": active.mode if active else "OBJECT"}
    return session.info(most=request.get("most", 200)) | {"user": about}, b""


def save(request, data):
    """The scene as a file. ``have``: the number of changes that whoever asks knows already."""
    notice()
    if Open.edits != Open.written:
        write()
    same = request.get("have") == Open.edits
    return {"edits": Open.edits, "same": same}, b"" if same else Path(Open.file).read_bytes()


def versioned(request, data):
    """What ``save`` returned is a version now."""
    Open.version, Open.versioned = request["version"], request["edits"]
    note()
    return status(request, data)


def view(request, data):
    """The 3D view as the user sees it, as PNG."""
    file = session.TEMP / "view.png"
    with here():
        if not bpy.context.area:
            raise Problem("The user has no 3D view open")
        bpy.ops.screen.screenshot_area(filepath=str(file), check_existing=False)
    picture = file.read_bytes()
    file.unlink()
    return {"view": "user"}, picture


OPS = {"status": status, "open": open_scene, "python": python, "add": add_file, "info": info, "save": save, "versioned": versioned, "view": view}
WAITS = {"open", "python", "add"}  # until the user has finished what they are doing


# ---------------------------------------------------------------------------- the connection


REQUESTS: queue.Queue = queue.Queue()


def interrupt() -> None:
    """Stops the model's code, as Ctrl+C does in a terminal."""
    if Open.running:
        ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(MAIN), ctypes.py_object(KeyboardInterrupt))


def listen(source) -> None:
    with contextlib.suppress(OSError):
        while len(head := source.read(8)) == 8:
            lengths = struct.unpack(">II", head)
            request, data = json.loads(source.read(lengths[0])), source.read(lengths[1])
            if request["op"] == "interrupt":
                interrupt()
            else:
                REQUESTS.put((request, data, time.monotonic()))
    leave()
    time.sleep(8)  # tick() writes the scene first, if it gets to it
    os._exit(0)


def leave(*_) -> None:
    Open.leaving = True


def answer(sink, request, data) -> None:
    try:
        text, file = OPS[request["op"]](request, data)
    except Problem as e:
        text, file = {"problem": str(e)}, b""
    except BaseException as e:
        traceback.print_exc()
        text, file = {"problem": f"Blender: {str(e).strip() or type(e).__name__}"}, b""
    text = json.dumps(text).encode()
    sink.write(struct.pack(">II", len(text), len(file)) + text)
    sink.write(file)
    sink.flush()


def tick(sink) -> float:
    if Open.leaving:
        with contextlib.suppress(Exception):
            notice()
            if Open.file and Open.edits != Open.written:
                write()
        os._exit(0)
    try:
        request, data, since = REQUESTS.get_nowait()
    except queue.Empty:
        if Open.file and Open.edits != Open.written and time.monotonic() - Open.last_write > WRITE_EVERY and not user_is_busy():
            with contextlib.suppress(RuntimeError, OSError):
                write()
            Open.last_write = time.monotonic()  # also if it failed
        return 0.05
    if request["op"] in WAITS and (doing := user_is_busy()):
        if time.monotonic() - since < PATIENCE:
            REQUESTS.put((request, data, since))
            return 0.1
        request = {"op": "busy"}
        OPS["busy"] = lambda *_: (_ for _ in ()).throw(Problem(f"You are in the middle of something in Blender ({doing}). Finish it, and try again"))
    try:
        answer(sink, request, data)
    except OSError:
        leave()
    return 0.01


def set_up() -> None:
    preferences = bpy.context.preferences
    preferences.view.show_splash = False
    preferences.edit.use_global_undo = True                # what makes it possible to take back what code did
    preferences.inputs.use_mouse_continuous = False        # the pointer is that of a browser, which nobody can move
    preferences.filepaths.use_file_compression = False     # Git stores the versions as differences
    preferences.filepaths.save_version = 0
    if not list(Path(bpy.utils.user_resource("CONFIG")).glob("startup.blend")):
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    area.spaces.active.shading.type = "MATERIAL"  # to see the colours
    handlers = bpy.app.handlers
    handlers.depsgraph_update_post.append(on_update)
    handlers.undo_post.append(on_step)
    handlers.redo_post.append(on_step)
    handlers.save_post.append(on_save)


def resume() -> None:
    """Goes on with the scene that was open when Blender ended."""
    left = json.loads(NOTES.read_text("utf-8"))
    bpy.ops.wm.open_mainfile(filepath=left["file"], load_ui=False, use_scripts=False)
    began(left["project"], left["version"], Path(left["file"]))
    if left["touched"]:
        Open.edits += 1


def main() -> None:
    set_up()
    host, _, port = os.environ["BLENDER_LIVE"].rpartition(":")
    connection = socket.create_connection((host, int(port)))
    source, sink = connection.makefile("rb"), connection.makefile("wb")

    def begin():  # once there is a window
        if not bpy.context.window_manager.windows:
            return 0.1
        if os.environ.get("BLENDER_RESUME"):
            with contextlib.suppress(OSError, ValueError, KeyError, RuntimeError):
                resume()
        signal.signal(signal.SIGTERM, leave)
        threading.Thread(target=listen, args=(source,), daemon=True).start()
        bpy.app.timers.register(lambda: tick(sink), first_interval=0.01, persistent=True)

    bpy.app.timers.register(begin, first_interval=0.1, persistent=True)


main()
