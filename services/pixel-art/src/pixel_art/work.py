"""What a model can do with SpriteKiln, and what it is told about it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from typing import Any

from studio_common.agent import Report, ToolError, image, text, tool
from studio_common.chats import Chat
from studio_common.runs import Job

from .page import Desk
from .pictures import Pictures
from .queue import ACTIVE, Queue
from .sprites import NoPicture, Sprite, draw
from .tools import SEED_MAX, Field, Tool, ToolProblem, Tools

MOST_RUNS = 8        # at once
MOST_DRAWN = 4       # results of one run in a picture
RECENT_RUNS = 12
DOWNLOAD = "It downloads {gb} GB first, once."

SYSTEM = """You make pixel art for games with SpriteKiln, a set of tools that run image and video models and then snap the result to a true pixel grid, a small palette and a clean cutout. You work through your own tools. The user has SpriteKiln's page open next to this chat, sees everything that you make appear there, and may use the same tools at the same time.

How to work:
- <now> says what the user has open and what was made last. "This", "it" or "the sprite" most often means what is selected there. Do what was asked. If something is open, choose what suits it and mention it at the end. Don't ask questions: nobody can answer before you are done.
- Pick the tool from the list below, read its settings with describe_tools, then run it with run_tools. Give only the settings that should differ from their defaults, which are well chosen.
- Every call of run_tools has to load large models first, which takes a minute or more. Put everything that doesn't depend on each other into one call, such as four characters, or three variations to choose from.
- {look}
- A run that fails or looks wrong: change the prompt, the settings or the seed, and try again, but not more than two or three times. Then say what the problem is.
- If the user wants to do something by hand, set it up for them with open_tool, and tell them what to do there.
- When it is done, answer in one to three sentences: what there is now, by its number such as 12.1, and what may be worth doing next. No list of settings.

Pictures have names:
- 12.1 is the first result of run 12, and 12.2 the second one. 12.1#3 is the third frame of an animation. Files that the user gave are named as in <now>.
- Results of one tool are what you give to the next one: make a sprite, and animate it, turn it, edit it, or give it equipment. For the same character in several pictures, always start from the same sprite instead of describing it again.

What makes good pixel art:
- Prompts for characters and things: one subject, seen in full, with its material and two or three main colours, such as "a stout dwarf blacksmith with a braided red beard, a leather apron and a hammer in the right hand". Style, size, background and palette have settings of their own, so they don't belong into the prompt.
- Sizes: 16 to 32 pixels for items and small characters, 48 to 64 for heroes, 96 to 128 for large enemies and portraits. Small sprites need few details and few colours: 8 to 16 for 32 pixels, 16 to 32 for larger ones.
- For sprites that belong together, use the same style, size and palette for all of them.
- Movements: describe one simple action with its direction, and what stays still. Few frames look like pixel art: 4 to 8 for walking and idling, 6 to 12 for attacks. Side views and views from the front animate best.
- Tool 10 animates any sprite, and 10b is better for walking from the side. Tool 10t is for sprites with a transparent background, and best for soft edges, glow, smoke, magic and long hair. Tools 14, 15, 21 and 28 need no model and take seconds. Tools 22 to 27 are for smooth 2D art, not for pixel art.

The tools of SpriteKiln:
{tools}"""
LOOK = "You see the results of run_tools, enlarged, with a checkerboard behind what is transparent. Compare them with what was asked for, and correct what is clearly wrong: missing or extra limbs, the wrong direction, parts that are cut off, a background that is still there. Use look for a closer view."
BLIND = "You can't see pictures. Go by what you are told about the results, such as their size, their colours and whether they are transparent, and tell the user to have a look."

PICTURE = "A picture's name, such as 12.1, 12.1#3 or the name of a file that the user gave"
SETTINGS = {"type": "object", "description": "Settings by their names from describe_tools, such as {\"3.subject\": \"a red potion\", \"3.art_width\": 32}. Leave out what stays at its default"}
PICTURES = {"type": "object", "description": "For tools that take pictures: a picture's name for each picture field, such as {\"2.image\": \"12.1\"}", "additionalProperties": {"type": "string"}}
NUMBER = {"type": "string", "description": "The number of the tool, such as 01 or 10b"}
DESCRIBE = tool("describe_tools", "Tells you which settings and pictures some tools take, with their defaults.", {"numbers": {"type": "array", "items": {"type": "string"}, "description": "The numbers of the tools, such as [\"01\", \"10\"]"}})
RUN = tool("run_tools", f"Runs tools, up to {MOST_RUNS} runs in one call, and waits until all of them are done. If something is wrong with one of them, nothing is run, and you are told what.", {
    "title": {"type": "string", "description": "What it does, for the user, in a few words, e.g. \"Make the dwarf in three variations\""},
    "runs": {"type": "array", "items": {"type": "object", "properties": {
        "tool": NUMBER, "settings": SETTINGS, "pictures": PICTURES,
        "variations": {"type": "integer", "minimum": 1, "maximum": 4, "description": "How often, each with another seed. 1 unless you say something else"},
        "seed": {"type": "integer", "description": "For the same result again, with other settings. Leave it out for a random one"},
        "fps": {"type": "number", "description": "How fast an animation plays"}}, "required": ["tool"]}}})
LOOK_TOOL = tool("look", "Shows you pictures, enlarged. All frames of an animation are shown at once.", {"pictures": {"type": "array", "items": {"type": "string"}, "description": f"{PICTURE}. Up to {MOST_DRAWN}"}})
LIST = tool("list_pictures", "Lists what was made, the newest first, and the files that the user gave.")
OPEN = tool("open_tool", "Opens a tool on the user's page with settings and pictures filled in, but doesn't run it: for what the user wants to do or finish by hand.", {"tool": NUMBER, "settings": SETTINGS, "pictures": PICTURES}, ["tool"])
SHOW = tool("show_picture", "Shows the user one of the results on their page.", {"picture": {"type": "string", "description": "Its name, such as 12.1"}})


def _object(value: Any, name: str) -> dict[str, Any]:
    if isinstance(value, str) and value.strip():  # some models put JSON into a text
        try:
            value = json.loads(value)
        except ValueError as e:
            raise ToolError(f"{name} has to be an object") from e
    if value and not isinstance(value, dict):
        raise ToolError(f"{name} has to be an object")
    return value or {}


def _list(value: Any, name: str) -> list[Any]:
    if isinstance(value, str) and value.strip().startswith("["):
        try:
            value = json.loads(value)
        except ValueError as e:
            raise ToolError(f"{name} has to be a list") from e
    if value and not isinstance(value, list):
        value = [value]
    return value or []


def catalogue(tools: Tools) -> str:
    lines = []
    for t in tools.tools.values():
        takes = f" Takes {', '.join(f.label.lower() for f in t.pictures)}." if t.pictures else ""
        lines.append(f"- {t.number} {t.name}: {t.about}{takes}{'' if t.uses_models else ' Needs no model.'}")
    return "\n".join(lines)


def _setting(f: Field) -> str:
    default = json.dumps(f.value, ensure_ascii=False)
    kind = {"choice": f"one of {json.dumps(f.options, ensure_ascii=False)}", "switch": "true or false", "whole": "whole number", "number": "number", "text": "text"}[f.kind]
    if f.kind in ("whole", "number") and None not in (f.least, f.most):
        kind += f" {f.least:g} to {f.most:g}"
    where = f"{f.section}: {f.label}" if f.section and f.section != f.label else f.label
    return f"- {f.key} ({where}): {kind}, default {default}" + (f". {' '.join(f.about.split())[:220]}" if f.about else "")


def describe(tools: Tools, t: Tool) -> str:
    lines = [f"Tool {t.number}, {t.name}. {t.about}"]
    needs = tools.models.about(tools.needs(t.graph))
    if needs["by_hand"]:
        lines.append(f"It can't run yet: the user has to download {', '.join(m['name'] for m in needs['by_hand'])} by hand first.")
    elif needs["files"]:
        lines.append(DOWNLOAD.format(gb=needs["gb"]))
    if t.pictures:
        lines += ["Pictures:", *(f"- {f.key} ({f.label})" for f in t.pictures)]
    usual, more = [f for f in t.fields if f.kind != "image" and not f.advanced], [f for f in t.fields if f.kind != "image" and f.advanced]
    lines += ["Settings:", *map(_setting, usual)] if usual else []
    lines += ["Seldom needed:", *map(_setting, more)] if more else []
    if t.speeds:
        lines.append(f"It makes an animation: fps is {t.graph[t.speeds[0]]['inputs']['fps']:g} unless you say something else.")
    return "\n".join(lines)


def told(sprites: Sequence[Sprite]) -> str:
    return "\n".join(f"- {s.ref} {s.label}{' (a step on the way)' if s.between else ''}: {s.kind}, {s.about()}" for s in sprites) or "- It has no pictures"


class PixelJob(Job):
    def __init__(self, tools: Tools, queue: Queue, pictures: Pictures, desk: Desk, chat: Chat, project: str, given: Sequence[str]):
        """``given``: the files in the input folder that came with this request."""
        self.tools, self.queue, self.pictures, self.desk = tools, queue, pictures, desk
        self.chat, self.project, self.given = chat, project, given
        self.made: list[dict[str, Any]] = []

    @property
    def sees(self) -> bool:
        return self.chat.settings.sees

    async def begin(self):
        known = [text(f"<now>\n{await asyncio.to_thread(self._now)}\n</now>")]
        system = SYSTEM.replace("{look}", LOOK if self.sees else BLIND).replace("{tools}", catalogue(self.tools))
        return system, [DESCRIBE, RUN, *([LOOK_TOOL] if self.sees else []), LIST, OPEN, SHOW], known

    def _now(self) -> str:
        lines, now = [], self.desk.now
        if not now:
            lines.append("The user doesn't have SpriteKiln's page open at the moment.")
        elif (t := self.tools.tools.get(str(now.get("tool")))) is not None:
            lines.append(f"The user has tool {t.number}, {t.name}, open.")
            values = now.get("values") if isinstance(now.get("values"), dict) else {}
            changed = {f.key: values[f.key] for f in t.fields if f.key in values and values[f.key] != f.value}
            if changed:
                lines.append(f"There, these settings differ from their defaults: {json.dumps(changed, ensure_ascii=False)[:3000]}")
        selected = now.get("selected")
        if isinstance(selected, dict) and (run := self.queue.get(str(selected.get("run")))):
            index = selected.get("index") if isinstance(selected.get("index"), int) else 1
            lines.append(f"Selected and shown there: {run['n']}.{max(1, index)}" + (f", frame {selected['frame']}" if isinstance(selected.get("frame"), int) else ""))
        if self.given:
            lines.append(f"Files that came with this request, to give to tools: {', '.join(self.given)}")
        lines += ["What was made last, the newest first:", self._runs(RECENT_RUNS)]
        return "\n".join(lines)

    def _runs(self, most: int) -> str:
        lines = []
        for run in list(self.queue.runs.values())[::-1][:most]:
            t = self.tools.tools[run["wf"]]
            who = "you" if run["by"] == self.project else "you, in another project" if run["by"] else "the user"
            head = f"Run {run['n']}, tool {t.number} {t.name}, by {who}: {run['summary'] or 'no text'}"
            if run["status"] != "success":
                lines.append(f"{head} ({'being made' if run['status'] in ACTIVE else run['status']})")
                continue
            lines += [head, told([s for s in self.queue.sprites(run) if not s.between])]
        return "\n".join(lines) or "Nothing yet."

    # ------------------------------------------------------------------ tools

    async def use(self, name: str, given: dict[str, Any], report: Report):
        try:
            match name:
                case "describe_tools":
                    numbers = [str(n) for n in _list(given.get("numbers"), "numbers")][:6]
                    report(doing="Read about the tools")
                    if not numbers:
                        raise ToolError("numbers is empty")
                    return "\n\n".join(describe(self.tools, self.tools.get(n)) for n in numbers)
                case "run_tools":
                    return await self._run(given, report)
                case "look" if self.sees:
                    report(doing="Look at the pictures")
                    names = [str(n) for n in _list(given.get("pictures"), "pictures")][:MOST_DRAWN]
                    if not names:
                        raise ToolError("pictures is empty")
                    sprites = [self._one(n) for n in names]
                    jpeg = await asyncio.to_thread(draw, sprites)
                    report(step={"kind": "look", "text": ", ".join(names), "image": self.chat.add_image(jpeg), "ok": True})
                    return [text(told(sprites)), image(jpeg)]
                case "list_pictures":
                    report(doing="List the pictures")
                    files = [f.name for f in self.pictures.files()[:40]]
                    return await asyncio.to_thread(self._runs, 40) + ("\nFiles that the user gave: " + ", ".join(files) if files else "")
                case "open_tool":
                    return self._open(given, report)
                case "show_picture":
                    return self._show(str(given.get("picture") or ""), report)
        except (ToolProblem, NoPicture) as e:
            raise ToolError(str(e)) from e
        raise ToolError(f"There is no tool called {name}")

    def _one(self, name: str) -> Sprite:
        """A picture, or a frame of it."""
        sprite, number = self.pictures.find(name)
        if number is None or not sprite.frames:
            return sprite
        frames = list(sprite.sheet["frames"].items()) if isinstance(sprite.sheet["frames"], dict) else [(str(i), f) for i, f in enumerate(sprite.sheet["frames"])]
        if not 1 <= number <= len(frames):
            raise NoPicture(f"{sprite.ref} has frames 1 to {len(frames)}")
        return Sprite(f"{sprite.ref}#{number}", sprite.label, "animation", sprite.file, sheet={"frames": dict([frames[number - 1]]), "meta": {}})

    def _prepared(self, given: dict[str, Any]) -> tuple[Tool, dict[str, Any], dict[str, str]]:
        """A tool with settings and pictures for it, all of them checked."""
        t = self.tools.get(str(given.get("tool") or ""))
        settings, pictures = _object(given.get("settings"), "settings"), given.get("pictures")
        if isinstance(pictures, list) or isinstance(pictures, str) and not pictures.strip().startswith("{"):  # without the names of the fields
            pictures = dict(zip((f.key for f in t.pictures), _list(pictures, "pictures")))
        pictures = {str(k): str(v) for k, v in _object(pictures, "pictures").items()}
        for f in t.pictures:  # they belong there, too
            if f.key in settings:
                pictures.setdefault(f.key, str(settings.pop(f.key)))
        files, settings = self.pictures.ready(t, pictures, settings)
        return t, settings, files

    async def _run(self, given: dict[str, Any], report: Report) -> list[dict[str, Any]]:
        title = str(given.get("title") or "Run SpriteKiln")[:120]
        report(doing=title)
        wanted, problems = [], []
        for i, one in enumerate(_list(given.get("runs"), "runs"), 1):
            try:
                one = _object(one, "Each of runs")
                t, settings, files = await asyncio.to_thread(self._prepared, one)
                if missing := [f"{f.key} ({f.label})" for f in t.pictures if f.key not in files and "example" in str(f.value)]:
                    raise ToolError(f"Tool {t.number} needs a picture for {', '.join(missing)}")
                seed, fps = one.get("seed"), one.get("fps")
                if seed is not None and (not isinstance(seed, int) or isinstance(seed, bool)) or fps is not None and not isinstance(fps, (int, float)):
                    raise ToolError("seed and fps have to be numbers")
                graph, *_ = self.queue.fill(t, settings, files, seed, fps)
                if by_hand := self.tools.models.about(self.tools.needs(graph))["by_hand"]:
                    raise ToolError(f"Tool {t.number} needs {by_hand[0]['name']}, which the user has to download by hand. The page of the tool says how")
                times = one.get("variations") if t.seeds and isinstance(one.get("variations"), int) else 1
                for n in range(max(1, min(4, times))):
                    wanted.append((t, settings, files, None if seed is None else min(SEED_MAX, seed + n), fps))
            except (ToolProblem, NoPicture, ToolError) as e:
                problems.append(f"Run {i} of the list: {e}")
        if not wanted and not problems:
            problems.append("runs is empty")
        if len(wanted) > MOST_RUNS:
            problems.append(f"{MOST_RUNS} runs at most, with their variations")
        if problems:
            report(step={"kind": "do", "text": title, "output": "\n".join(problems), "ok": False})
            raise ToolError("\n- ".join(["Nothing was run.", *problems]))
        runs = []
        try:
            for t, settings, files, seed, fps in wanted:
                runs.append(self.queue.add(t, settings, files, seed, fps, by=self.project))
            self.made += runs
            out: list[dict[str, Any]] = []
            for i, run in enumerate(runs, 1):
                out += await self._result(run, f"{title} ({i} of {len(runs)})" if len(runs) > 1 else title, report)
            return out
        except asyncio.CancelledError:
            for run in reversed(runs):
                await self.queue.cancel(run["pid"])
            raise

    async def _result(self, run: dict[str, Any], title: str, report: Report) -> list[dict[str, Any]]:
        waiting = asyncio.ensure_future(self.queue.wait(run["pid"]))
        try:
            while not (await asyncio.wait({waiting}, timeout=1))[0]:
                progress = run["progress"]
                doing = run["message"] + (f", {round(100 * progress['step'] / progress['total'])} %" if progress["total"] > 1 else "")
                report(doing=f"{title}: {doing}" if doing else title)
        finally:
            waiting.cancel()
        t = self.tools.tools[run["wf"]]
        about = f"{t.name}: {run['summary']}" if run["summary"] else t.name
        if run["status"] != "success":
            said = run["error"] or "It was cancelled by the user"
            report(step={"kind": "do", "text": about, "output": said, "ok": False})
            return [text(f"Run {run['n']} (tool {t.number}) failed: {said}")]
        sprites = await asyncio.to_thread(self.queue.sprites, run)
        final = [s for s in sprites if not s.between] or sprites
        notes = "\n".join(f"{n['label']}: {n['text']}"[:600] for n in run["texts"])
        seed = "" if run["seed"] is None else f", seed {run['seed']}"
        out = [text(f"Run {run['n']} (tool {t.number}{seed}) made:\n{await asyncio.to_thread(told, final)}" + (f"\nNotes:\n{notes}" if notes else ""))]
        step = {"kind": "do", "text": f"{about} ({run['n']}.1)" if final else about, "output": "", "ok": True}
        if drawable := [s for s in final if s.file.is_file()][:MOST_DRAWN]:
            try:
                jpeg = await asyncio.to_thread(draw, drawable)
            except NoPicture as e:
                out.append(text(str(e)))
            else:
                step["image"] = self.chat.add_image(jpeg)
                out += [image(jpeg)] if self.sees else []
        report(step=step)
        return out

    def _open(self, given: dict[str, Any], report: Report) -> str:
        t, settings, files = self._prepared(given)
        _, values, _, fps = t.fill(settings, files)
        self.desk.order(open=t.id, values=values, fps=fps)
        report(step={"kind": "do", "text": f"Open {t.name} for you", "ok": True})
        return "It is open there now." if self.desk.is_open else "The user doesn't have the page open at the moment, so it may not have opened. Name the tool in your answer."

    def _show(self, name: str, report: Report) -> str:
        sprite, _ = self.pictures.find(name)
        run, _, index = sprite.ref.partition(".")
        if not index.isdigit() or (found := self.queue.get(run)) is None:
            raise ToolError("Only results of tools can be shown, such as 12.1")
        self.desk.order(show=found["pid"], index=int(index))
        report(step={"kind": "do", "text": f"Show {sprite.ref}", "ok": True})
        return "It is shown there now." if self.desk.is_open else "The user doesn't have the page open at the moment."

    async def end(self, entry: dict[str, Any]) -> None:
        if done := [r for r in self.made if r["status"] == "success"]:
            entry["runs"] = [{"id": r["pid"], "name": f"{r['n']} {self.tools.tools[r['wf']].name}"} for r in done]
