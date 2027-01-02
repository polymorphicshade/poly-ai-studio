"""Doing the work, one project after the other, also after you close the page."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import shutil
import tempfile
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageFilter

from . import video
from .models import Settings
from .store import NotFound, Store, new_id, new_seed
from .studio import Studio, StudioError

log = logging.getLogger("uvicorn.error")
FIND_SIZE = 2048    # pixels on the longer side of the picture in which faces are looked for
ROOM = 0.25         # around a face that is extracted, as a share of it
# What decides which part of the video is made anew
AREA = ("person", "smooth", "margin", "area", "share")
NAMES = {"area": "face_area", "margin": "face_margin", "share": "face_share", "colour": "face_colour", "model": "variant"}  # what Wan calls them


class Missing(Exception):
    """Something has to be there first."""


class Busy(Exception):
    """This can't be changed while the project is being worked on."""


@dataclass
class Run:
    state: str = "idle"              # idle, waiting (for another project) or running
    stage: str | None = None         # find, extract, check, picture, try or whole
    message: str = ""
    step: int = 0                    # of the job in the other service
    total: int = 0
    preview: str | None = None
    error: str | None = None         # why the last run ended early
    task: asyncio.Task | None = field(default=None, repr=False)

    def shown(self) -> dict[str, Any]:
        return {"state": self.state, "stage": self.stage, "message": self.message, "progress": {"step": self.step, "total": self.total},
                "preview": self.preview, "error": self.error}

    def update(self, job: dict[str, Any]) -> None:
        progress = job.get("progress") or {}
        self.step, self.total = progress.get("step") or 0, progress.get("total") or 0
        self.message, self.preview = job.get("message") or "", job.get("preview")


# ---------------------------------------------------------------------- what Wan is asked for

def part_of(project: dict[str, Any]) -> tuple[float, float]:
    """From where to where the face is changed, in seconds."""
    settings, length = project["settings"], project["video"]["duration"]
    end = min(length, settings["end"] or length)
    if settings["start"] >= end:
        raise Missing(f"The part that is changed begins at {settings['start']:.2f} s, but it or the video ends at {end:.2f} s")
    return settings["start"], end


def _options(project: dict[str, Any], names: tuple[str, ...], start: float, seconds: float) -> dict[str, Any]:
    settings, spot = project["settings"], project["spot"]
    out = {NAMES.get(n, n): settings[n] for n in names if settings[n] not in (None, "", {})}
    if spot:
        out |= {"person_x": spot["x"], "person_y": spot["y"], "person_at": spot["at"]}
    # All of the video, if nothing else was asked for: its length isn't known exactly.
    whole = start <= 0 and seconds >= project["video"]["duration"] - 0.001
    return out if whole else out | {"start": round(start, 3), "seconds": max(0.1, round(seconds, 3))}


def check_options(project: dict[str, Any]) -> dict[str, Any]:
    start, end = part_of(project)
    return _options(project, AREA, start, end - start)


def face_options(project: dict[str, Any], start: float, seconds: float) -> dict[str, Any]:
    skip = {"start", "end", "seed"} | ({"negative_prompt"} if project["settings"]["guidance"] <= 1 else set())
    return _options(project, tuple(n for n in Settings.model_fields if n not in skip), start, seconds)


def checked(project: dict[str, Any]) -> str:
    """Changes when the area that is made anew does, which makes the check out of date."""
    s = project["settings"]
    parts = [project["video"]["version"], project["spot"], s["start"], s["end"], *(s[n] for n in AREA)]
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:16]


def picture_prompt(prompt: str, change: bool) -> str:
    if change:
        return f"{prompt.rstrip('.')}. It stays the same person: keep the facial structure, eyes, nose, mouth and skin, and everything else that isn't mentioned."
    return f"{prompt.rstrip('.')}. A portrait of one person from the front, looking into the camera. The head fills most of the picture. Even, soft light, sharp details, a plain grey background."


def as_png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def cut_out(head: Image.Image, outline: bytes) -> Image.Image:
    """The head on nothing, with a soft edge."""
    with Image.open(io.BytesIO(outline)) as found:
        mask = found.convert("L")
    if mask.size != head.size:
        mask = mask.resize(head.size)
    if not mask.getbbox():
        raise StudioError("The face couldn't be told from its background")
    soft = ImageChops.darker(mask, mask.filter(ImageFilter.GaussianBlur(1)))  # never further out than the outline
    image = head.convert("RGBA")
    image.putalpha(soft)
    return image


# ---------------------------------------------------------------------- the work

Work = Callable[[Run, Path], Awaitable[None]]


class Runs:
    def __init__(self, store: Store, studio: Studio):
        self.store, self.studio = store, studio
        self._runs: dict[str, Run] = {}
        self._turn = asyncio.Lock()

    def status(self, project_id: str) -> dict[str, Any]:
        return (self._runs.get(project_id) or Run()).shown()

    def busy(self, project_id: str) -> bool:
        run = self._runs.get(project_id)
        return bool(run and run.task)

    def must_be_idle(self, project_id: str) -> None:
        if self.busy(project_id):
            raise Busy("This project is being worked on. Stop that first, or wait until it is done")

    async def close(self) -> None:
        await asyncio.gather(*(self.stop(i) for i in list(self._runs)))

    async def stop(self, project_id: str) -> None:
        run = self._runs.get(project_id)
        if run and (task := run.task):
            task.cancel()
            await asyncio.wait({task})
            run.state, run.task = "idle", None  # one that hadn't begun yet didn't do it itself

    async def settled(self, project_id: str) -> None:
        run = self._runs.get(project_id)
        if run and run.task:
            await asyncio.wait({run.task})

    async def leave(self, project_id: str) -> None:
        await self.stop(project_id)
        self._runs.pop(project_id, None)

    def _begin(self, project: dict[str, Any], stage: str, work: Work) -> None:
        self.must_be_idle(project["id"])
        run = self._runs[project["id"]] = Run(state="waiting", stage=stage)
        run.task = asyncio.create_task(self._work(run, work))

    async def _work(self, run: Run, work: Work) -> None:
        try:
            async with self._turn:
                run.state = "running"
                temp = Path(await asyncio.to_thread(tempfile.mkdtemp, prefix="new-", dir=self.store.folder))
                try:
                    await work(run, temp)
                finally:
                    shutil.rmtree(temp, ignore_errors=True)
        except (StudioError, Missing, ValueError) as e:
            run.error = str(e)
        except NotFound:
            pass
        except Exception:
            log.exception("A run failed")
            run.error = "Something went wrong. The log of this service has the details"
        finally:
            run.state, run.stage, run.task = "idle", None, None
            run.update({})

    @staticmethod
    def _need(project: dict[str, Any], face: bool = False) -> None:
        if not project["video"]:
            raise Missing("Add a video first")
        if face and not project["face"]:
            raise Missing("Add a picture of the face first")

    def find(self, project: dict[str, Any], at: float) -> None:
        self._need(project)
        at = round(min(at, video.last_time(project["video"])), 3)
        source = self.store.video_file(project, project["video"]["version"])

        async def work(run: Run, temp: Path) -> None:
            picture = temp / "frame.png"
            await asyncio.to_thread(video.frame, source, at, picture)
            faces = await self.studio.find(picture, run.update)
            self.store.get(project["id"])
            shutil.move(picture, self.store.path(project, "people.png"))
            project["people"] = {"version": new_id(), "at": at, "faces": faces}
            self.store.save(project)

        self._begin(project, "find", work)

    def extract(self, project: dict[str, Any], picture: bytes | None, at: float | None, cutout: bool, **about: Any) -> None:
        """Every face in a picture, or at a moment of the video, becomes a picture of its own. ``picture``: as PNG. ``cutout``: also without its background."""
        source = None
        if picture is None:
            self._need(project)
            at = round(min(at or 0, video.last_time(project["video"])), 3)
            about["at"] = at
            source = self.store.video_file(project, project["video"]["version"])

        async def work(run: Run, temp: Path) -> None:
            whole, small = temp / "whole.png", temp / "small.png"

            def prepare() -> None:
                if source:
                    video.frame(source, at, whole)
                else:
                    whole.write_bytes(picture)
                with Image.open(whole) as image:  # the faces are found in a smaller one, and cut out of this one
                    image.thumbnail((FIND_SIZE, FIND_SIZE))
                    image.convert("RGB").save(small)

            await asyncio.to_thread(prepare)
            found = await self.studio.find(small, run.update)
            if not found:
                raise Missing("No face was found in this picture. It has to be seen well enough, and not only from behind")
            made: list[tuple[bytes, tuple[int, int], bytes | None]] = []
            for i, face in enumerate(found, 1):
                run.update({"progress": {"step": i - 1, "total": len(found)}, "message": f"Face {i} of {len(found)}"})
                try:
                    head, box = await asyncio.to_thread(video.head_and_place, whole, face["box"], ROOM)
                except ValueError:  # somebody far away
                    continue
                data, cut = await asyncio.to_thread(as_png, head), None
                if cutout:
                    outline = await self.studio.outline(data, box)
                    cut = await asyncio.to_thread(lambda head=head, outline=outline: as_png(cut_out(head, outline)))
                made.append((data, head.size, cut))
            if not made:
                raise Missing("The faces in this picture are too small")
            self.store.get(project["id"])
            before = project["face"]
            added = [self.store.add_face(project, data, size, "extracted", cut, **about) for data, size, cut in made]
            if len(added) > 1:  # nobody knows yet which one is meant
                project["face"] = before or added[0]["id"]
                self.store.save(project)

        self._begin(project, "extract", work)

    def check(self, project: dict[str, Any]) -> None:
        self._need(project)
        options, key = check_options(project), checked(project)
        source = self.store.video_file(project, project["video"]["version"])

        async def work(run: Run, temp: Path) -> None:
            info = await self.studio.check(source, options, temp / "check.mp4", run.update)
            self.store.get(project["id"])
            shutil.move(temp / "check.mp4", self.store.path(project, "check.mp4"))
            about = info.get("face") or {}
            project["check"] = {"version": new_id(), "key": key, "frames": info.get("frames"), "seen": about.get("frames"), "pixels": about.get("pixels")}
            self.store.save(project)

        self._begin(project, "check", work)

    def picture(self, project: dict[str, Any], prompt: str, face_id: str | None, seed: int | None) -> None:
        source = self.store.face_file(project, self.store.face(project, face_id)["id"]) if face_id else None
        seed = new_seed() if seed is None else seed

        async def work(run: Run, temp: Path) -> None:
            made = temp / "face.png"
            await self.studio.picture(picture_prompt(prompt, source is not None), source, seed, made, run.update)
            self.store.get(project["id"])
            with Image.open(made) as image:
                size = image.size
            self.store.add_face(project, made.read_bytes(), size, "made", prompt=prompt, seed=seed)

        self._begin(project, "picture", work)

    def start(self, project: dict[str, Any], only: tuple[float, float] | None = None) -> None:
        """``only``: try it on a short part, from where and for how long."""
        self._need(project, face=True)
        start, end = part_of(project)
        if only:
            start = min(max(only[0], start), max(start, end - only[1]))
            end = min(end, start + only[1])
        settings, source, face = dict(project["settings"]), project["video"]["version"], project["face"]
        seed = settings["seed"] if settings["seed"] is not None else new_seed()
        options = face_options(project, start, end - start) | {"seed": seed, "keep_rest": not only}
        files = self.store.video_file(project, source), self.store.face_file(project, face)

        async def work(run: Run, temp: Path) -> None:
            made = temp / "made.mp4"
            job = await self.studio.face(*files, options, made, run.update)
            self.store.get(project["id"])
            info, about = await asyncio.to_thread(video.probe, made), (job.get("info") or {}).get("face") or {}
            result = self.store.new_result(project, "try" if only else "whole", {
                "source": source, "face": face, "spot": project["spot"], "seed": seed, "start": round(start, 3) if only else 0.0,
                "seconds": info["duration"], "width": info["width"], "height": info["height"],
                # In how many frames the face was seen, and whether there was one in the picture
                "seen": about.get("frames"), "found": about.get("found", True), "settings": settings,
            })
            await asyncio.to_thread(shutil.move, made, self.store.result_file(project, result))  # to another disk, perhaps
            self.store.add_result(project, result)

        self._begin(project, "try" if only else "whole", work)
