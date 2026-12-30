"""The model at work: it gets a request and tools for Blender, and uses them until it is done.

All providers are asked through Anthropic's Messages API, by way of AI Studio's gateway: Qwen Chat and OpenRouter have it too.

Each request is a conversation of its own that begins with the scene as it is and what was said before. So it doesn't matter which
model did the last one, or that somebody has gone back to an older version since. While it goes on, it is only added to."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Callable, Sequence
from typing import Any

import anthropic

from studio_common.attachments import Attached, content as as_content

from .models import Settings
from .desktop import LiveScene
from .worker import Closed, Gone, Scene, WorkerError

DEFAULT_MODEL = "claude-opus-5-6"
VIEWS = ["camera", "perspective", "front", "back", "left", "right", "top", "bottom"]
EARLIER = 12            # requests to repeat
MOST_SCENE = 24_000     # characters
MOST_SHOWN = 20_000     # characters of code or output to keep for people

SYSTEM = """You build and change 3D scenes in Blender 5.3 for someone who describes what they want. You work through tools. {who}

How to work:
- Build with run_python, in steps of one or a few related objects, so that a mistake costs little. If code fails, the scene is as it was before that call. Every call starts without the variables of the one before, so find objects by name.
- {look}
- Models that the user gives are in the scene already when you begin: <files> says which objects came from them. Look at them first. Change those objects themselves instead of building them again, and keep their shape, names, materials and UV maps except for what should be different. They can be one single mesh, turned, or in another unit (STL files are often in millimetres).
- Other files from the user, such as notes or a list of sizes, are in the message as text and pictures. Go by them.
- Do what was asked and leave the rest of the scene alone. If something is open, choose what suits the scene and mention it at the end. Don't ask questions: nobody can answer before you are done.
- When it is done, answer in one to three sentences: what is there now, and what may still be worth changing. No code, no lists of every object.

What makes a good scene:
- Metres and Z up, real-world sizes, things standing on the ground and not in it or above it. Clear names for objects and materials ("Oak trunk", not "Cylinder.003").
- Shapes with enough detail to be recognized: bevels, several parts, variation. Use bmesh, modifiers, curves and instances of the same mesh rather than thousands of separate objects.
- A camera that shows what matters (scene.camera), and lights or a sky, unless the scene is only a model for a game.
- The scene is often exported to Unity or Godot, which only understand the Principled BSDF with plain values or image textures. Procedural textures get lost there. If the user wants to export those, bake them to images with Cycles (device CPU), and pack the images.

Blender 5.3 differs from what you may remember:
- {window}Prefer bpy.data and bmesh to operators that need a view, and render with Cycles only. The render settings are the user's; you need no renders of your own, except for baking.
- Materials and worlds always have a node tree. Inputs of the Principled BSDF are called Base Color, Metallic, Roughness, IOR, Alpha, Specular IOR Level, Subsurface Weight, Transmission Weight, Coat Weight, Sheen Weight, Emission Color and Emission Strength.
- mesh.use_auto_smooth is gone: use mesh.shade_smooth() or the operator object.shade_smooth_by_angle. The engine for real time is called BLENDER_EEVEE.
- Actions have no fcurves any more. Use keyframe_insert, and to reach curves: action.layers[0].strips[0].channelbag(action.slots[0]).fcurves
- There is no internet, and there are no files to open. Images have to be made with code, and packed."""
LOOK = "Look at the result with the look tool after every larger step, and correct what is wrong: things that float, overlap or face the wrong way, colours, proportions, the camera. Never finish without having looked at the last change."
BLIND = "You can't see pictures. Check sizes and positions with scene_info and with code, and calculate where things have to be so that they touch and don't overlap."
ALONE = "Nobody else touches the scene meanwhile."
TOGETHER = """The user has the scene open in Blender, sees every change as you make it, and may work in it at the same time.
- "This", "it" or "here" may mean what they have selected: <scene> and scene_info say so under "user". Look with view "user" at what they are looking at.
- Things may have changed since you last looked, so read a value before you build on it. Leave what they are working on alone unless they ask for it, and don't change their selection, mode or view without a reason.
- They can take back each of your steps with Ctrl+Z."""
WINDOWS = {False: "It runs without a window. ", True: "Never open files, start a new scene, render in the window or quit Blender: that takes the user's work away. "}

PYTHON = {
    "name": "run_python",
    "description": "Runs Python code inside Blender, on the open scene. bpy is there already; import anything else from the standard library, bmesh, mathutils or numpy. "
                   "Returns what the code prints, and which objects are new or gone. If it raises an error, nothing it did is kept and you get the traceback. It may take a few minutes at most.",
    "input_schema": {"type": "object", "properties": {
        "title": {"type": "string", "description": "What it does, for the user, in a few words, e.g. \"Add the roof\""},
        "code": {"type": "string", "description": "The code"}}, "required": ["title", "code"]},
}
INFO = {
    "name": "scene_info",
    "description": "Lists the objects of the scene with their type, place, size, rotation, parent, materials, modifiers and number of faces, and the camera and frame range.",
    "input_schema": {"type": "object", "properties": {}},
}
LOOK_TOOL = {
    "name": "look",
    "description": "Renders a picture of the scene and shows it to you. \"camera\" is what the scene's camera sees. The other views fit the whole scene into the picture, or only the objects in focus. "
                   "If the scene has no light yet, there is some for the picture.",
    "input_schema": {"type": "object", "properties": {
        "view": {"type": "string", "enum": VIEWS, "description": "From where. perspective: from the front, at the right and above"},
        "focus": {"type": "array", "items": {"type": "string"}, "description": "Names of objects to look at closely. Leave it out for everything"},
        "frame": {"type": "integer", "description": "For animations: the frame to show"}}, "required": ["view"]},
}

LOOK_LIVE = json.loads(json.dumps(LOOK_TOOL))  # with one more view
LOOK_LIVE["input_schema"]["properties"]["view"]["enum"].append("user")
LOOK_LIVE["input_schema"]["properties"]["view"]["description"] += ". user: exactly what the user has on the screen now; focus and frame don't matter then"


class AgentError(Exception):
    """The work ended early. The message is for people."""


def first_message(request: str, images: list[bytes], chat: list[dict[str, Any]], info: dict[str, Any] | None, picture: bytes | None, sees: bool,
                  files: Sequence[str] = (), documents: Sequence[Attached] = ()) -> list[dict[str, Any]]:
    """What the model has to know: what was said, what there is, and what is wanted. ``files``: what each model that came with the request brought."""
    content: list[dict[str, Any]] = []
    earlier = []
    for entry in chat[-2 * EARLIER:]:
        said = " ".join((entry["text"] or entry.get("error") or "").split())
        earlier.append(f"{'User' if entry['role'] == 'user' else 'You'}: {said[:1500]}" + (f" (with {', '.join(had)}, which you can't see any more)" if (had := entry.get("documents")) else ""))
    if earlier:
        content.append(_text("<earlier>\n" + "\n".join(earlier) + "\n</earlier>"))
    if info and info.get("objects"):
        content.append(_text(f"<scene>\n{_short(json.dumps(info, ensure_ascii=False), MOST_SCENE)}\n</scene>"))
        if picture and sees:
            content += [_text("This is what it looks like now:"), _image(picture)]
    else:
        content.append(_text("The scene is empty."))
    if images and sees:
        content += [_text("Pictures from the user, for this request:"), *map(_image, images)]
    if files:
        content.append(_text("<files>\nFrom the user, for this request. They are in the scene already:\n" + "\n".join(f"- {f}" for f in files) + "\n</files>"))
    content += as_content(documents)
    content.append(_text(f"<request>\n{request}\n</request>"))
    return content


def _text(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def _image(jpeg: bytes) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[:most]}… ({len(text) - most} characters left out)"


class Agent:
    def __init__(self, gateway_url: str, http_client: Any = None):
        """``http_client``: for tests, instead of the network."""
        paths = {"local": "", "anthropic": "/providers/anthropic", "openrouter": "/providers/openrouter"}
        # The gateway adds the keys. What is given here only keeps the library from looking for one.
        self.clients = {name: anthropic.AsyncAnthropic(base_url=gateway_url + path, api_key="ai-studio", timeout=900, max_retries=2, http_client=http_client)
                        for name, path in paths.items()}

    async def close(self) -> None:
        for client in self.clients.values():
            await client.close()

    def _request(self, settings: Settings, live: bool = False) -> dict[str, Any]:
        """What is the same in every round."""
        model = "qwen" if settings.provider == "local" else settings.model or DEFAULT_MODEL  # Qwen Chat takes any name there
        out: dict[str, Any] = {
            "model": model, "max_tokens": 16_000,
            "system": SYSTEM.replace("{look}", LOOK if settings.sees else BLIND).replace("{who}", TOGETHER if live else ALONE).replace("{window}", WINDOWS[live]),
            "tools": [PYTHON, INFO, *([LOOK_LIVE if live else LOOK_TOOL] if settings.sees else [])],
        }
        if settings.provider == "local":
            out["output_config"] = {"effort": settings.effort}
            if settings.model:
                out["extra_body"] = {"use_model": settings.model}
        elif settings.provider == "anthropic":
            out["cache_control"] = {"type": "ephemeral"}
            if re.match(r"claude-(opus|sonnet|fable|mythos|haiku)-5", model):  # older ones differ in what they take
                out |= {"max_tokens": 64_000, "output_config": {"effort": settings.effort}}
                if "haiku" not in model:  # if its safety checks decline a harmless request, another model answers it
                    out |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        return out

    async def work(self, settings: Settings, content: list[dict[str, Any]], scene: Scene | LiveScene, report: Callable[..., None], keep_image: Callable[[bytes], str]) -> str:
        """Returns the model's last words. ``report(step=…)`` for each thing it did, ``report(text=…)`` while it writes."""
        client, request = self.clients[settings.provider], self._request(settings, scene.live)
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        for number in range(1, settings.steps + 1):
            report(text="", number=number)
            answer = await self._ask(client, request, messages, report)
            said = "\n\n".join(b.text.strip() for b in answer.content if b.type == "text" and b.text.strip())
            calls = [b for b in answer.content if b.type == "tool_use"]
            if answer.stop_reason == "refusal":
                raise AgentError("The model declined this request")
            if answer.stop_reason == "pause_turn" or answer.stop_reason == "tool_use" and calls:
                messages.append({"role": "assistant", "content": [_plain(b) for b in answer.content]})
                if said:
                    report(step={"kind": "say", "text": said})
                if calls:  # all results in one message
                    messages.append({"role": "user", "content": [await self._use(call, settings, scene, report, keep_image) for call in calls]})
                continue
            if answer.stop_reason == "max_tokens":
                raise AgentError("The model's answer was too long and was cut off. Ask for less at once" + (f"\n\n{said}" if said else ""))
            if answer.stop_reason not in ("end_turn", "stop_sequence"):
                raise AgentError(f"The model stopped early ({answer.stop_reason})")
            return said
        raise AgentError(f"It isn't finished after {settings.steps} steps. Write \"go on\" to continue, or allow more steps")

    async def _ask(self, client: anthropic.AsyncAnthropic, request: dict[str, Any], messages: list[dict[str, Any]], report: Callable[..., None]) -> Any:
        source = client.beta.messages if "betas" in request else client.messages
        try:
            async with source.stream(**request, messages=messages) as stream:
                async for event in stream:
                    if event.type == "text":
                        report(text=event.snapshot)
                answer = await stream.get_final_message()
        except anthropic.APIStatusError as e:
            raise AgentError(_reason(e)) from e
        except anthropic.APIConnectionError as e:
            raise AgentError("The model can't be reached, or stopped in the middle of its answer") from e
        except (anthropic.AnthropicError, ValueError) as e:  # such as arguments for a tool that aren't JSON
            raise AgentError(f"The model gave an answer that can't be read: {e}") from e
        report(usage=answer.usage)
        return answer

    async def _use(self, call: Any, settings: Settings, scene: Scene | LiveScene, report: Callable[..., None], keep_image: Callable[[bytes], str]) -> dict[str, Any]:
        given = call.input if isinstance(call.input, dict) else {}
        result: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.id}
        try:
            if call.name == "run_python":
                code, title = given.get("code"), str(given.get("title") or "Change the scene")[:120]
                if not isinstance(code, str) or not code.strip():
                    raise WorkerError("The code is missing")
                report(doing=title)
                answer = await scene.python(code, title)
                shown = "\n".join(filter(None, (str(answer.get("output") or "").strip(), str(answer.get("error") or ""))))
                report(step={"kind": "python", "text": title, "code": code[:MOST_SHOWN], "output": shown[:MOST_SHOWN], "ok": bool(answer.get("ok"))})
                if not answer.get("ok"):
                    return result | {"is_error": True, "content": f"{shown}\n\nThe scene is as it was before this call."}
                about = [f"{word}: {', '.join(map(str, answer[key]))}" for key, word in (("added", "New objects"), ("removed", "Removed objects")) if answer.get(key)]
                return result | {"content": "\n".join(filter(None, (shown, *about))) or "Done."}
            if call.name == "scene_info":
                report(doing="Read the scene")
                return result | {"content": _short(json.dumps((await scene.ask("info"))[0], ensure_ascii=False), MOST_SCENE)}
            if call.name == "look" and settings.sees:
                view, focus, frame = given.get("view"), given.get("focus") or [], given.get("frame")
                views = [*VIEWS, "user"] if scene.live else VIEWS
                if view not in views or not isinstance(focus, list) or not (frame is None or isinstance(frame, int)):
                    raise WorkerError(f"view has to be one of {', '.join(views)}, focus a list of names, and frame a number")
                report(doing="Look at the scene")
                about, picture = await scene.ask("look", view=view, focus=[str(f) for f in focus], frame=frame)
                report(step={"kind": "look", "text": ", ".join([str(about.get("view")), *map(str, focus)]), "image": keep_image(picture), "ok": True})
                note = "" if about.get("lit") else " (the scene has no light of its own yet, so some was added for this picture)"
                return result | {"content": [_image(picture), _text(f"View: {about.get('view')}{note}")]}
            raise WorkerError(f"There is no tool called {call.name}")
        except Closed as e:
            raise AgentError(str(e)) from e
        except Gone as e:
            return result | {"is_error": True, "content": f"{e}. The scene is as it was after the last run_python that worked."}
        except WorkerError as e:
            return result | {"is_error": True, "content": str(e)}


def _plain(block: Any) -> dict[str, Any]:
    """A part of the answer as it came, to send it back."""
    return {k: v for k, v in block.to_dict(mode="json").items() if k != "parsed_output"}


def _reason(e: anthropic.APIStatusError) -> str:
    body = e.body if isinstance(e.body, dict) else {}
    error = body.get("error", body)
    text = str(error.get("message") if isinstance(error, dict) else error or "") or e.message
    if "too long" in text or "context" in text and e.status_code == 400:
        return f"The model can't hold any more of this work. What is done is kept: write \"go on\" to continue. ({text})"
    if "image" in text and e.status_code in (400, 404, 500):
        return f"This model may not be able to see pictures. If so, turn that off in the settings of the project. ({text})"
    if e.status_code == 503 and not text:
        return "The model isn't running"
    return f"The model's server says: {text}"
