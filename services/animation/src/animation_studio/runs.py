"""Doing the work: poses, key pictures and the video, one step after the other, also after you close the page.

Projects take turns. All pictures of a project are made before its video, so that the GPU changes models as rarely as possible.
"""

from __future__ import annotations

import asyncio
import io
import logging
from dataclasses import dataclass, field
from typing import Any

from PIL import Image, ImageOps

from . import plan
from .models import MAX_FRAMES, MIN_FRAMES, Settings
from .store import NotFound, Store, new_seed
from .studio import Studio, StudioError

log = logging.getLogger("uvicorn.error")
STAGES = ("poses", "pictures", "video")
MOVED = 0.01  # a skeleton that differs by less makes the same picture


class Missing(Exception):
    """Something has to be there first."""


class Busy(Exception):
    """This can't be changed while the project is being worked on."""


@dataclass
class Run:
    state: str = "idle"              # idle, waiting (for another project) or running
    stage: str | None = None         # poses, pictures or video
    frame: str | None = None         # the key frame that is worked on
    done: int = 0                    # of the pictures of this stage
    count: int = 0
    message: str = ""
    step: int = 0                    # of the job in the other service
    total: int = 0
    preview: str | None = None
    error: str | None = None         # why the last run ended early
    task: asyncio.Task | None = field(default=None, repr=False)

    def shown(self) -> dict[str, Any]:
        return {"state": self.state, "stage": self.stage, "frame": self.frame, "done": self.done, "count": self.count, "message": self.message,
                "progress": {"step": self.step, "total": self.total}, "preview": self.preview, "error": self.error}

    def begin(self, stage: str, count: int) -> None:
        self.stage, self.done, self.count = stage, 0, count
        self.job(None)

    def job(self, frame: str | None, message: str = "") -> None:
        self.frame, self.message, self.step, self.total, self.preview = frame, message, 0, 0, None

    def update(self, job: dict[str, Any]) -> None:
        progress = job.get("progress") or {}
        self.step, self.total = progress.get("step") or 0, progress.get("total") or 0
        self.message, self.preview = job.get("message") or "", job.get("preview")


# ---------------------------------------------------------------------- what a project is like right now

def settings_of(project: dict[str, Any]) -> Settings:
    return Settings(**project["settings"])


def size_of(project: dict[str, Any]) -> tuple[int, int] | None:
    return plan.canvas(settings_of(project), project["avatar"], project["motion"]) if project["avatar"] else None


def avatar_person(project: dict[str, Any]) -> dict | None:
    avatar = project["avatar"] or {}
    return avatar.get("edited") or plan.largest(avatar.get("pose"))


def poses_of(project: dict[str, Any]) -> tuple[dict[str, dict | None], bool]:
    """The skeleton of each key frame on the canvas, and whether they could be fitted to the character."""
    size = size_of(project)
    if not size or not project["motion"]:
        return {}, False
    settings = settings_of(project)
    frames = project["frames"]
    own = plan.on_canvas(avatar_person(project), project["avatar"], size)
    fitted, matched = plan.fit_poses([plan.largest(f["pose"]) for f in frames], project["motion"], own, size, settings)
    out = {}
    for frame, person in zip(frames, fitted):
        edited = frame["edited"]
        out[frame["id"]] = plan.on_canvas(edited["person"], edited, size) if edited else person
    return out, matched


def _recipe(project: dict[str, Any], frame: dict[str, Any]) -> str:
    """What a key picture is made from, besides the pose."""
    s = settings_of(project)
    face = [project["face"]["version"], s.face_again, s.face_again and s.face_hair] if project["face"] else []
    return plan.key(project["avatar"]["version"], size_of(project), plan.picture_prompt(s, False), s.consistent, s.strength, s.picture_steps, s.picture_cfg,
                    s.picture_cfg > 1 and s.negative_prompt, s.picture_model, frame_seed(project, frame), *face)


def frame_seed(project: dict[str, Any], frame: dict[str, Any]) -> int:
    fixed = project["settings"]["seed"]
    return next(s for s in (frame["seed"], fixed, project["seed"]) if s is not None)


def _same(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None or a.keys() != b.keys():
        return a is b
    pairs = [(p, q) for part in a for p, q in zip(a[part], b[part])]
    return all((p is None) == (q is None) and (p is None or max(abs(p[0] - q[0]), abs(p[1] - q[1])) < MOVED) for p, q in pairs)


def stale(project: dict[str, Any], frame: dict[str, Any], person: dict | None) -> bool:
    """Whether a key picture was made from something else than what the project has now."""
    picture = frame["picture"]
    return not picture["own"] and (picture["key"] != _recipe(project, frame) or not _same(picture["pose"], person))


# ---------------------------------------------------------------------- the work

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

    def start(self, project: dict[str, Any], until: str, again: bool = False, only: str | None = None) -> None:
        """``only``: the ID of a key frame whose picture is made again."""
        self.must_be_idle(project["id"])
        if not project["frames"]:
            raise Missing("Choose the key frames first" if project["motion"] else "Add a video with the motion first")
        if until != "poses" and not project["avatar"]:
            raise Missing("Add a picture of the character first")
        if until == "video" and len(project["frames"]) < MIN_FRAMES:
            raise Missing("A video needs at least two key frames")
        run = self._runs[project["id"]] = Run(state="waiting")
        run.task = asyncio.create_task(self._work(project, run, until, again, only))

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

    async def _work(self, project: dict[str, Any], run: Run, until: str, again: bool, only: str | None) -> None:
        try:
            async with self._turn:
                run.state = "running"
                await self._poses(project, run)
                if until != "poses":
                    await self._pictures(project, run, again, only)
                if until == "video":
                    await self._video(project, run)
        except (StudioError, Missing, ValueError) as e:
            run.error = str(e)
        except NotFound:
            pass
        except Exception:
            log.exception("A run failed")
            run.error = "Something went wrong. The log of this service has the details"
        finally:
            run.state, run.stage, run.task = "idle", None, None
            run.job(None)

    async def _poses(self, project: dict[str, Any], run: Run) -> None:
        avatar = project["avatar"]
        frames = [f for f in project["frames"] if f["pose"] is None]
        look = avatar is not None and avatar["pose"] is None and not avatar.get("edited") and project["settings"]["retarget"] != "off"
        if not frames and not look:
            return
        run.begin("poses", len(frames) + look)
        # Hands and face are always looked for, so that they can be turned on later.
        if look:
            run.job(None, "The character")
            avatar["pose"] = await self.studio.pose(await self._read(self.store.path(project, "avatar.png")), True, True, run.update)
            self.store.save(project)
            run.done += 1
        for frame in frames:
            run.job(frame["id"])
            frame["pose"] = await self.studio.pose(await self._read(self.store.frame_file(project, frame)), True, True, run.update)
            self.store.save(project)
            run.done += 1

    @staticmethod
    async def _read(file) -> bytes:
        return await asyncio.to_thread(file.read_bytes)

    async def _face(self, project: dict[str, Any]) -> bytes | None:
        return await self._read(self.store.path(project, "face.png")) if project["face"] else None

    async def _pictures(self, project: dict[str, Any], run: Run, again: bool, only: str | None) -> None:
        poses, _ = poses_of(project)

        def wanted(frame):
            if only:
                return frame["id"] == only
            if not frame["picture"]:
                return True
            return not frame["picture"]["own"] and (again or stale(project, frame, poses[frame["id"]]))

        todo = [f for f in project["frames"] if wanted(f)]
        if not todo:
            return
        for frame in todo:
            if not (poses[frame["id"]] or {}).get("body"):
                raise Missing(f"Nobody was found in the key frame at {frame['time']:.2f} s. Remove it, or draw its skeleton")
        run.begin("pictures", len(todo))
        avatar = await self._read(self.store.path(project, "avatar.png"))
        waiting = [f["id"] for f in todo]
        for frame in todo:
            run.job(frame["id"])
            settings, size = settings_of(project), size_of(project)
            poses, _ = poses_of(project)
            person, recipe, seed = poses[frame["id"]], _recipe(project, frame), frame_seed(project, frame)
            first = next((f for f in project["frames"] if f["picture"] and f["id"] not in waiting), None) if settings.consistent else None
            references = [avatar]
            if first:
                references.append(await self._read(self.store.picture_file(project, first)))
            face = await self._face(project)
            if face:
                references.append(face)
            pose = {"width": size[0], "height": size[1], "people": [person]}
            same = {"width": size[0], "height": size[1], "seed": seed, "steps": settings.picture_steps, "cfg": settings.picture_cfg,
                    "negative_prompt": settings.negative_prompt if settings.picture_cfg > 1 else None, "variant": settings.picture_model or None}
            data = await self.studio.picture(plan.picture_prompt(settings, first is not None, face is not None), pose, references, {**same, "strength": settings.strength}, run.update)
            if face and settings.face_again and (box := plan.head(person, size)):
                run.job(frame["id"], "The face")
                data = await self.studio.face(data, face, box, {**same, "keep_hair": not settings.face_hair}, run.update)
            self.store.set_picture(project, frame, data, own=False, key=recipe, pose=person, seed=seed)
            waiting.remove(frame["id"])
            run.done += 1

    async def _video(self, project: dict[str, Any], run: Run) -> None:
        run.begin("video", 0)
        settings, size, frames = settings_of(project), size_of(project), list(project["frames"])
        if settings.loop:
            if len(frames) >= MAX_FRAMES:
                raise Missing(f"A loop can have {MAX_FRAMES - 1} key frames at most, because the first one comes again at the end")
            frames.append(frames[0])

        def load(file) -> bytes:
            image = ImageOps.fit(Image.open(file).convert("RGB"), size, Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.save(out, "PNG")
            return out.getvalue()

        pictures = [await asyncio.to_thread(load, self.store.picture_file(project, f)) for f in frames]
        lengths, speed = plan.timing([f["time"] for f in project["frames"]], settings, project["motion"]["duration"])
        prompt = settings.prompt or plan.DEFAULT_PROMPT
        seed = settings.seed if settings.seed is not None else new_seed()
        job, data = await self.studio.video(pictures, await self._face(project) if settings.face_video else None, {
            "prompt": prompt, "prompts": [f["prompt"] for f in frames[:-1]], "segment_seconds": lengths, "chain": settings.chain,
            "end_frame_strength": settings.hold,
            # The shape comes from the pictures, and only the size from these.
            "width": settings.video_size, "height": settings.video_size, "seed": seed, "steps": settings.video_steps,
        }, run.update)
        if speed != 1 or settings.interpolation != "none":
            run.job(None, "Setting the speed")
            data = await self.studio.change_speed(job, speed, settings.interpolation, run.update)
        self.store.add_video(project, data, {"seconds": round(sum(lengths) / speed, 2), "seed": seed, "prompt": prompt, "frames": len(project["frames"]), "loop": settings.loop})
