"""Making the clips, one after the other: first the sound, then the video. A face in a video is followed through it before that, once.

The video needs the GPU, and whose turn that is, is for the gateway to say. So when everything else is ready, this service sends a
request to itself through the gateway: ``render``, which only comes back in when the others have made room."""

from __future__ import annotations

import asyncio
import logging
import math
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterable, Iterator, Optional

import numpy as np
from poly_character.models import Part, Voice
from poly_character.studio import StudioError

from . import film, pictures, video
from .engine import FPS, MODELS, RATE, VIDEO, Engine, Stopped
from .store import ORIGINAL, Clip, NotFound, Store, new_seed
from .studio import Studio

log = logging.getLogger("uvicorn.error")

AFTER = 0.4             # seconds that go on after the last word, so that the mouth closes
IDLE_SECONDS = 8        # of an idle loop, which then goes back to its beginning the way it came
MOST_SECONDS = 900
KEPT = 200              # clips that failed or were cancelled, idle loops and looks, which are only remembered
CANVAS = 1024           # the size in which Qwen Image gets the square


class Busy(RuntimeError):
    pass


@dataclass(eq=False)
class Work:
    """What a clip needs while it is being made."""

    clip: Clip
    version: str                            # of the square or the video, when the clip was asked for
    square: Optional[pictures.Square] = None  # None: the face is in a video
    voice: Optional[Voice] = None           # speaks the text; without one and without a recording, the clip is silent
    upload: Optional[bytes] = None
    folder: Optional[Path] = None           # for the files that nobody needs afterwards: face.png is the square, whole.png the picture
    sound: Optional[Path] = None
    samples: Optional[np.ndarray] = None
    source: str = ""                        # of a look: which picture it was made from
    use: bool = True                        # and whether the face has it from then on
    live: Optional[Path] = None             # the video, while it grows
    stop: bool = False
    ready: bool = False                     # waits for its turn on the GPU
    making: Optional[asyncio.Future] = None
    task: Optional[asyncio.Task] = None
    news: asyncio.Event = field(default_factory=asyncio.Event)  # set when it is over


class Clips:
    def __init__(self, store: Store, studio: Studio, engine: Engine, finder: Callable[[Callable[[str], None]], film.Look]):
        self.store, self.studio, self.engine, self.finder = store, studio, engine, finder
        self.work: dict[str, Work] = {}
        self._line = asyncio.Lock()
        self._added = asyncio.Event()

    async def close(self) -> None:
        for work in list(self.work.values()):
            self._stop(work)
        if tasks := {work.task for work in self.work.values() if work.task}:
            await asyncio.wait(tasks, timeout=5)

    # ------------------------------------------------------------------ what clients do

    def start(self, face: dict[str, Any], kind: str, quality: Optional[str], seed: Optional[int], voice: Optional[Voice] = None, part: Optional[Part] = None,
              text: str = "", silent: bool = False, upload: Optional[bytes] = None, whole: Optional[bool] = None, to_end: bool = False,
              look: Optional[str] = None, use: bool = True) -> Clip:
        """``part``: what is said, only with words that can be. ``text``: as it was written, or for a look, what changes."""
        in_video = bool(face["video"])
        look = ORIGINAL if in_video else look or face["look"]
        picture = self.store.look_file(face, look)
        if kind == "look":
            whole = True
        whole = not in_video and (face["whole"] if whole is None else whole)
        width, height = self.store.size(face, whole)
        clip = Clip(id=uuid.uuid4().hex[:12], face=face["id"], kind=kind, name=face["name"], quality=VIDEO.name if in_video else quality or face["quality"],
                    seed=new_seed() if seed is None else seed, text=text, how=part.model_dump(exclude={"text"}, exclude_defaults=True) if part else {},
                    voice=voice.model_dump() if voice else None, silent=silent, look=look, whole=whole, to_end=in_video and to_end, width=width, height=height)
        # In the order they came, however coarse the clock is.
        clip.created = max([clip.created, *(c.created + 1e-5 for c in self.store.clips.values())])
        folder = Path(tempfile.mkdtemp(prefix="talk-"))
        work = Work(clip, face["version"], None if in_video else pictures.Square(**face["square"]), voice, upload, folder, source=face["source"], use=use)
        try:
            if work.square:  # as it is now: it can change while the clip waits
                pictures.cut(picture, work.square, folder / "face.png", CANVAS if kind == "look" else pictures.SIDE)
                if whole:
                    shutil.copyfile(picture, folder / "whole.png")
        except OSError:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self.store.clips[clip.id] = clip
        self.work[clip.id] = work
        work.task = asyncio.create_task(self._run(work, face, part))
        work.task.add_done_callback(lambda _: self._ended(work))
        self._forget_old()
        self._added.set()
        self._added = asyncio.Event()
        return clip

    def _forget_old(self) -> None:
        rest = sorted((c for c in self.store.clips.values() if c.over and (c.kind != "speech" or c.status != "done")), key=lambda c: c.created)
        for clip in rest[:-KEPT]:
            self.store.clips.pop(clip.id)

    def coming_loop(self, face: dict[str, Any]) -> Optional[Clip]:
        """The idle loop that is being made for a face, as it is now."""
        return next((w.clip for w in self.work.values() if w.clip.face == face["id"] and w.clip.kind == "idle" and self._fits(w, face) and not w.clip.over), None)

    def coming_look(self, face: dict[str, Any]) -> Optional[Clip]:
        """The look that is being made for a face, or the first of them."""
        return next((w.clip for w in self.work.values() if w.clip.face == face["id"] and w.clip.kind == "look" and not w.clip.over), None)

    @staticmethod
    def _fits(work: Work, face: dict[str, Any]) -> bool:
        """Whether a loop shows what the videos of the face show now."""
        return work.version == face["version"] and (work.square is None or work.clip.whole == face["whole"])

    async def settled(self, clip: Clip) -> None:
        if work := self.work.get(clip.id):
            await work.news.wait()

    async def after(self, face_id: str, created: float, seconds: float) -> Optional[Clip]:
        """The next clip in which a face speaks, as soon as there is one."""
        until = time.monotonic() + seconds
        while True:
            added = self._added
            clips = [c for c in self.store.shown(face_id) if c.created > created and c.status not in ("error", "cancelled")]
            if clips:
                return clips[-1]
            try:
                await asyncio.wait_for(added.wait(), max(0.0, until - time.monotonic()))
            except asyncio.TimeoutError:
                return None

    def _stop(self, work: Work) -> None:
        if work.stop or work.clip.over:
            return
        work.stop = True
        self._finish(work, "cancelled")
        if work.task:
            work.task.cancel()

    def cancel(self, clip: Clip) -> None:
        """What the model has begun ends after the second it is working on."""
        if work := self.work.get(clip.id):
            self._stop(work)

    def delete(self, clip: Clip) -> None:
        self.cancel(clip)
        self.store.forget(clip)

    # ------------------------------------------------------------------ doing the work

    def _finish(self, work: Work, status: str, error: Optional[str] = None) -> None:
        clip = work.clip
        clip.status, clip.error, clip.finished = status, error, time.time()
        clip.message = {"done": "Done", "error": "Failed", "cancelled": "Cancelled"}[status]
        work.news.set()

    def _ended(self, work: Work) -> None:
        """Here, because a task that is cancelled before it began never runs."""
        if not work.clip.over:
            self._finish(work, "cancelled")
        if work.clip.file and work.clip.status != "done":  # it was cancelled just when it was done
            self.store.video(work.clip).unlink(missing_ok=True)
        self.work.pop(work.clip.id, None)
        shutil.rmtree(work.folder, ignore_errors=True)

    async def _run(self, work: Work, face: dict[str, Any], part: Optional[Part]) -> None:
        clip = work.clip
        try:
            async with self._line:
                clip.status, clip.started = "running", time.time()
                try:
                    if clip.kind == "look":
                        await self._look(work, face)
                    elif work.square is None and not self.store.has_film(face):
                        await self._prepare(work, face)
                    if clip.kind == "speech" or (clip.kind == "idle" and work.square):
                        speech = await self._sound(work, part)
                        clip.message, work.ready = "Waiting for the GPU", True
                        # The Best model may need all of the GPU.
                        await self.studio.render(clip.id, speech if MODELS[clip.quality].live else None)
                finally:
                    if work.making:  # the thread works in the folder, and stops at the next piece
                        await asyncio.wait({work.making})
                if work.stop:  # just when it was done
                    return
                if clip.kind == "idle" and work.square:
                    if not self._fits(work, self.store.face(clip.face)):
                        raise ValueError("The picture was changed in the meantime")
                    self.store.set_idle(face, clip.id)
                clip.step = clip.total
                self._finish(work, "done")
                self.store.keep(clip)
        except (StudioError, NotFound, ValueError, RuntimeError, OSError) as e:
            if not clip.over:
                self._finish(work, "error", str(e))
        except Exception as e:
            log.exception("The clip %s failed", clip.id)
            if not clip.over:
                self._finish(work, "error", f"{type(e).__name__}: {e}")

    async def _look(self, work: Work, face: dict[str, Any]) -> None:
        """Has Qwen Image change the square, and puts it back into the picture."""
        clip = work.clip
        clip.message = "Waiting for the GPU"

        def update(job: dict[str, Any]) -> None:
            progress = job.get("progress") or {}
            clip.step, clip.total = progress.get("step") or 0, progress.get("total") or 0
            clip.message = job.get("message") or "Changing the picture"

        prompt = (f"{clip.text.rstrip('.')}. It stays the same person: keep the facial structure. Unless it is mentioned, also keep the position, the size and the "
                  "direction of the head, the hair, the clothes, the background and the light.")
        made = await self.studio.picture(prompt, work.folder / "face.png", clip.seed, update)
        await asyncio.to_thread(pictures.tune, work.folder / "whole.png", work.square, made, work.folder / "look.png")
        if self.store.face(clip.face)["source"] != work.source:
            raise ValueError("The picture was changed in the meantime")
        self.store.add_look(face, clip, work.folder / "look.png")
        if work.use:
            self.store.use_look(face, clip.id)

    async def _prepare(self, work: Work, face: dict[str, Any]) -> None:
        """Follows the face through its video. This takes as long as that is, or longer, but only once."""
        clip = work.clip
        clip.step, clip.total = 0, math.ceil(face["video"]["seconds"])

        def report(message: str) -> None:
            if not clip.over:
                clip.message = message

        def step(frames: int) -> None:
            clip.step = min(clip.total, frames // FPS)

        # Next to where it will be, so that it only has to be renamed.
        folder, size = self.store.path(face, f".film-{clip.id}"), self.store.size(face, True)
        folder.mkdir()
        try:
            work.making = asyncio.ensure_future(asyncio.to_thread(film.prepare, self.store.path(face, "video.mp4"), size, folder, self.finder, report, step, lambda: work.stop))
            try:
                frames = await asyncio.shield(work.making)
            finally:
                await asyncio.wait({work.making})  # the thread works in the folder
            if not frames:  # it was stopped
                return
            if self.store.face(clip.face)["version"] != work.version:
                raise ValueError("The video was changed in the meantime")
            self.store.set_film(face, folder, clip.id)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        if clip.kind == "idle":
            clip.seconds = round(frames / FPS, 2)
        else:
            clip.step = clip.total = 0

    async def _sound(self, work: Work, part: Optional[Part]) -> Optional[str]:
        """Records what is said. Returns the service that did."""
        clip, voice = work.clip, None
        if clip.kind == "idle":
            work.samples = np.zeros(IDLE_SECONDS * RATE, np.float32)
            return None
        work.sound = work.folder / "sound"
        if work.upload is not None:
            clip.message = "Reading the recording"
            data, work.upload = work.upload, None
        else:
            voice = work.voice or await self.studio.any_voice()
            clip.message = "Recording the voice"
            data = await self.studio.speak(voice, [part])
        await asyncio.to_thread(work.sound.write_bytes, data)
        sound = await asyncio.to_thread(video.listen, work.sound)
        if len(sound) > MOST_SECONDS * RATE:
            raise ValueError(f"This takes longer than {MOST_SECONDS // 60} minutes to say. Make several clips of it")
        work.samples = np.concatenate([sound, np.zeros(round(AFTER * RATE), np.float32)])
        return voice.engine if voice else None

    async def render(self, clip_id: str) -> None:
        """Makes the video of a clip that is ready for it. The gateway sees to it that nobody else uses the GPU until this returns."""
        work = self.work.get(clip_id)
        if work is None or not work.ready or work.stop:
            raise Busy("This clip isn't waiting for its video")
        if work.making and not work.making.done():
            raise Busy("The video of this clip is being made")
        work.making = asyncio.ensure_future(asyncio.to_thread(self._make, work))
        try:
            await asyncio.shield(work.making)
        except Stopped:
            pass

    def _make(self, work: Work) -> None:
        """In a thread."""
        clip = work.clip
        scene = film.Film(*(self.store.folder / clip.face / name for name in ("idle.mp4", "track.npz", "known.npy"))) if work.square is None else None
        sound = work.samples
        if scene and clip.to_end:
            sound = np.pad(sound, (0, max(0, scene.length * RATE // FPS - len(sound))))
        frames = math.ceil(len(sound) / RATE * FPS)
        clip.step, clip.total = 0, math.ceil(frames / FPS)

        def report(message: str) -> None:
            if not clip.over:
                clip.message = message

        live = work.folder / "live.mp4"
        recorder = video.Recorder(live, None if clip.silent or clip.kind == "idle" else work.sound, (clip.width, clip.height))
        done, kept = 0, []
        try:
            with ThreadPoolExecutor(film.threads()) as pool:
                place = pictures.Place(work.folder / "whole.png", work.square) if clip.whole else None

                def show(squares: np.ndarray) -> Iterable[np.ndarray]:
                    return pool.map(place.put, squares) if place else squares

                def filmed() -> Iterator[tuple[int, Iterable[np.ndarray]]]:
                    with closing(self.engine.redraw(scene, sound, frames, report, lambda: work.stop)) as pieces:
                        for numbers, shown, made in pieces:
                            yield len(numbers), pool.map(scene.put, numbers, shown, made)

                def pictured() -> Iterator[tuple[int, Iterable[np.ndarray]]]:
                    with closing(self.engine.speak(clip.quality, work.folder / "face.png", sound, clip.seed, report, lambda: work.stop)) as pieces:
                        for piece in pieces:
                            piece = piece[:frames - done]
                            if clip.kind == "idle":
                                kept.append(piece)
                            yield len(piece), show(piece)

                with closing(filmed() if scene else pictured()) as pieces:
                    for count, piece in pieces:
                        recorder.write(piece)
                        work.live = live  # not before, so that nobody sees the start of a try that ran out of memory
                        done += count
                        clip.step = done // FPS
                if kept:  # back to the beginning, without the first and the last frame twice
                    back = np.concatenate(kept)[-2:0:-1]
                    for start in range(0, len(back), FPS):
                        recorder.write(show(back[start:start + FPS]))
                    done += len(back)
            if work.stop:
                raise Stopped
            clip.seconds = round(done / FPS, 2)
            if clip.kind == "speech":
                self.store.name_file(clip)
            recorder.finish(self.store.video(clip))
        finally:
            recorder.abandon()

    # ------------------------------------------------------------------ watching

    async def watch(self, clip: Clip) -> AsyncIterator[bytes]:
        """The video from its beginning, as far as it is there, and then the rest as it is made."""
        work = self.work.get(clip.id)
        while work and not clip.over and not (work.live and work.live.is_file()):
            await asyncio.sleep(0.05)
        try:
            file = open(work.live, "rb") if work and work.live else None
        except OSError:  # it was finished and tidied away just now
            file = None
        if file is None:
            if clip.status == "done":
                yield await asyncio.to_thread(self.store.video(clip).read_bytes)
            return
        with file:
            while True:
                over = clip.over
                while chunk := file.read(256 * 1024):
                    yield chunk
                if over:
                    return
                await asyncio.sleep(0.05)
