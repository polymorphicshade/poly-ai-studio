"""What the service does: reads the motion of a video, fits it onto a character and makes the video.

``Engine`` holds at most one model. Only the job queue calls it, one job at a time.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import math
import random
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, fields
from pathlib import Path

from PIL import Image

from . import loras, pose
from .models import build_pipeline, free_memory
from .retarget import MODES as RETARGET
from .retarget import Retarget
from .sampler import MIN_FRAMES, SAMPLERS, TRAINED_FRAMES, Sampler, Stopped, plan, set_scheduler
from .variants import MOCK, Variant, get_variant
from .video import VideoWriter, probe, read_frames

log = logging.getLogger(__name__)

MODES = {"animate": "The character moves, in its own picture", "replace": "The character takes the person's place in the video"}
AREAS = {"480p": 832 * 480, "720p": 1280 * 720}
ASPECTS = {"auto": None, "16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "3:4": 3 / 4, "1:1": 1.0}
MAX_FRAMES = 3600
# "The person in the video is making movements", which is what the model was trained and is meant to be used with.
DEFAULT_PROMPT = "视频中的人在做动作"
DEFAULT_NEGATIVE = (
    "Bright tones, overexposed, static, blurred details, subtitles, style, works, paintings, images, static, overall gray, "
    "worst quality, low quality, JPEG compression residue, ugly, incomplete, extra fingers, poorly drawn hands, poorly drawn "
    "faces, deformed, disfigured, misshapen limbs, fused fingers, still picture, messy background, three legs, many people "
    "in the background, walking backwards"
)
STEPS = {True: 6, False: 20}  # in fast mode or not


def limited(default, low, high, description=""):
    return field(default=default, metadata={"min": low, "max": high, "description": description})


def choice(default, choices, description=""):
    return field(default=default, metadata={"choices": list(choices), "description": description})


def text(default, description=""):
    return field(default=default, metadata={"description": description})


@dataclass
class Options:
    """Everything that can be set. The web UI, the API and its documentation read the limits from here."""

    mode: str = choice("animate", MODES, "animate: the character moves in its own picture. replace: it takes the person's place in the video")
    # The size and length
    resolution: str = choice("480p", AREAS, "How many pixels a frame has. 720p takes about three times as long and more GPU memory")
    aspect: str = choice("auto", ASPECTS, "auto: that of the character's picture (animate) or of the video (replace)")
    width: int | None = limited(None, 256, 1280, "Instead of resolution and aspect, together with height. Rounded to 16")
    height: int | None = limited(None, 256, 1280, "Instead of resolution and aspect, together with width. Rounded to 16")
    start: float = limited(0.0, 0, 36000, "Where in the video to start, in seconds")
    seconds: float | None = limited(None, 0.1, 600, "How much of the video to use. Empty: all of it")
    fps: float | None = limited(None, 8, 30, "Frames per second. Empty: as in the video, up to 30. Fewer are made faster")
    # The motion
    retarget: str = choice("bones", RETARGET, "off: the skeleton as in the video. fit: as large as the character and where it stands. bones: also with its proportions. Not used by replace")
    person: str = choice("largest", pose.PEOPLE, "Whom to follow when the video shows several people")
    smooth: float = limited(0.3, 0, 0.95, "Takes shaking out of the motion. High values also soften fast moves")
    hands: bool = text(True, "Follow the fingers too")
    expressions: bool = text(True, "Follow the face too")
    mask_shape: str = choice("box", pose.MASKS, "replace: what is painted anew. body keeps more of the background, box has more room for hair and clothes")
    mask_margin: float = limited(0.12, 0, 0.5, "replace: how far that reaches around the person, as a share of their height")
    # The model
    fast: bool = text(True, "Use the LightX2V LoRA: 6 steps instead of 20")
    steps: int | None = limited(None, 1, 60, "Empty: 6 in fast mode, 20 otherwise")
    guidance: float = limited(1.0, 1, 10, "How strictly to follow the prompt. Everything over 1 takes twice as long, and is not meant for fast mode")
    shift: float = limited(5.0, 1, 12, "Higher: more steps for the large shapes. Lower: more for details")
    sampler: str = choice("unipc", SAMPLERS)
    seed: int | None = limited(None, 0, 2**31 - 1, "Empty: a random one")
    relight: bool = text(True, "replace: use Wan's relighting LoRA, so that the character gets the light of the video")
    relight_strength: float = limited(1.0, 0, 2, "replace: the strength of the relighting LoRA")
    fast_strength: float = limited(1.0, 0, 2, "The strength of the fast mode's LoRA")
    segment_frames: int = limited(TRAINED_FRAMES, MIN_FRAMES, 121, "How many frames are made at once. Fewer need less GPU memory, more than 77 were not trained")
    context_frames: int = choice(1, (1, 5), "How many frames a segment takes over from the one before. 5 joins fast movements better")
    audio: bool = text(True, "Keep the sound of the video")
    preview: bool = text(True, "Show what the video looks like while it is being made")
    loras: dict = field(default_factory=dict, metadata={"description": "Your own LoRAs and their strengths, as JSON: {\"name\": 0.8}. See /api/loras"})

    def validate(self) -> Options:
        for f in fields(self):
            value, meta = getattr(self, f.name), f.metadata
            if "choices" in meta and value not in meta["choices"]:
                raise ValueError(f"{f.name} must be one of {', '.join(map(str, meta['choices']))}")
            if "min" in meta and value is not None and not (meta["min"] <= value <= meta["max"]):
                raise ValueError(f"{f.name} must be between {meta['min']} and {meta['max']}")
        if (self.width is None) != (self.height is None):
            raise ValueError("width and height go together")
        if not isinstance(self.loras, dict):
            raise ValueError('loras must be a JSON object, like {"name": 0.8}')
        known = loras.scan() if self.loras else []
        for name, weight in self.loras.items():
            if name not in known:
                raise ValueError(f"There is no LoRA '{name}'. There are: {', '.join(known) or 'none'}")
            if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not -2 <= weight <= 2:
                raise ValueError("The strength of a LoRA must be between -2 and 2")
        return self

    def adapters(self) -> dict[str, float]:
        out = {}
        if self.fast:
            out["fast"] = self.fast_strength
        if self.relight and self.mode == "replace":
            out["relight"] = self.relight_strength
        return out | {f"own/{name}": float(weight) for name, weight in self.loras.items()}


@dataclass
class Hooks:
    """How a job hears about its progress, and is stopped."""

    folder: Path
    progress: Callable[[int, int], None] = lambda step, total: None
    status: Callable[[str], None] = lambda message: None
    preview: Callable[[bytes], None] = lambda png: None
    cancelled: Callable[[], bool] = lambda: False

    def check(self) -> None:
        if self.cancelled():
            raise Stopped


@dataclass
class Result:
    video: Path
    seed: int | None = None
    variant: str | None = None
    info: dict = field(default_factory=dict)
    extras: dict[str, Path] = field(default_factory=dict)


def output_size(opts: Options, source: tuple[int, int]) -> tuple[int, int]:
    """In pixels, both sides a multiple of 16."""
    if opts.width and opts.height:
        return round(opts.width / 16) * 16, round(opts.height / 16) * 16
    aspect = ASPECTS[opts.aspect] or min(2.4, max(1 / 2.4, source[0] / source[1]))
    height = math.sqrt(AREAS[opts.resolution] / aspect)
    return max(256, round(height * aspect / 16) * 16), max(256, round(height / 16) * 16)


def output_fps(opts: Options, source: float) -> float:
    """The model knows 30 frames a second. Fewer of the video's own are better than repeated ones, which look like a stutter."""
    if opts.fps:
        return opts.fps
    while source > 31:
        source /= 2
    return round(max(8.0, min(30.0, source)), 3)


def place(image: Image.Image, size: tuple[int, int], crop: bool) -> Image.Image:
    """The picture in another size: it fills it and loses its edges, or all of it is in and the rest is black."""
    image = flatten(image)
    k = (max if crop else min)(size[0] / image.width, size[1] / image.height)
    scaled = image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.Resampling.LANCZOS)
    out = Image.new("RGB", size)
    out.paste(scaled, ((size[0] - scaled.width) // 2, (size[1] - scaled.height) // 2))
    return out


def flatten(image: Image.Image) -> Image.Image:
    """Without transparency. Cut-out characters get a grey background, which the model can move them on."""
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, (128, 128, 128, 255)), image)
    return image.convert("RGB")


@dataclass
class Motion:
    """The person of a video in every frame, and where the frames come from."""

    video: Path
    size: tuple[int, int]
    fps: float
    start: float
    people: list[dict | None]
    audio: bool

    @property
    def frames(self) -> int:
        return len(self.people)

    @property
    def found(self) -> int:
        return sum(p is not None for p in self.people)


class Engine:
    def __init__(self, variant: str | None = None, offload: str = "auto"):
        self.default_variant = variant
        self.offload = offload
        self.variant: Variant | None = None
        self.pipe = None
        self._detector = None
        self._poses: OrderedDict[tuple, list[dict]] = OrderedDict()  # small, and slow to find

    # ------------------------------------------------------------------ models

    @property
    def loaded(self) -> list[str]:
        return ([self.variant.name] if self.variant else []) + (["pose detector"] if self._detector else [])

    def load(self, name: str | None, hooks: Hooks) -> Variant:
        variant = get_variant(name or self.default_variant)
        if self.variant is not variant:
            self.unload()
            started = time.time()
            self.pipe = object() if variant is MOCK else build_pipeline(variant, self.offload, hooks.status)
            self.variant = variant
            hooks.status(f"Loaded {variant.label} in {time.time() - started:.0f} s")
        return variant

    def unload(self) -> dict:
        names = self.loaded
        self.pipe = self.variant = self._detector = None
        return {"unloaded": names, "vram": free_memory()}

    # ------------------------------------------------------------------ poses

    def _detect(self, image: Image.Image, mock: bool, hooks: Hooks) -> dict:
        if mock:
            from .mock import detect

            return detect(image)
        if self._detector is None:
            from .dwpose import DWPose

            hooks.status("Loading the pose detector")
            self._detector = DWPose(hooks.status)
        return self._detector(image)

    def _is_mock(self, name: str | None) -> bool:
        return get_variant(name or self.default_variant) is MOCK

    def motion(self, video: Path, opts: Options, hooks: Hooks, mock: bool) -> Motion:
        """Finds the poses. They are remembered, so making another video with the same motion starts right away."""
        info = probe(video)
        k = min(1.0, 1920 / max(info.width, info.height))  # 4K has nothing to add
        size = (round(info.width * k / 2) * 2, round(info.height * k / 2) * 2)
        fps = output_fps(opts, info.fps)
        limit = min(MAX_FRAMES, max(1, round(opts.seconds * fps))) if opts.seconds else MAX_FRAMES
        with open(video, "rb") as f:
            key = (hashlib.file_digest(f, "sha256").hexdigest(), fps, opts.start, limit, mock)
        poses = self._poses.get(key)
        if poses is None:
            expected = min(limit, max(1, round((info.duration - opts.start) * fps))) if info.duration else 0
            poses = []
            for frame in read_frames(video, fps, size, opts.start, limit):
                hooks.check()
                poses.append(self._detect(frame, mock, hooks))
                if len(poses) % 10 == 1:
                    hooks.status(f"Reading the motion: frame {len(poses)}{f' of {expected}' if expected >= len(poses) else ''}")
            self._poses[key] = poses
            while len(self._poses) > 8:
                self._poses.popitem(last=False)
        self._poses.move_to_end(key)
        people = pose.steady(pose.follow(poses, opts.person), opts.smooth, fps)
        if not any(people):
            raise ValueError("Nobody was found in this part of the video. It has to show a person, at least from the waist up.")
        return Motion(video, size, fps, opts.start, people, info.audio)

    def character(self, image: Image.Image, mock: bool, hooks: Hooks) -> dict | None:
        hooks.status("Looking at the character")
        return pose.follow([self._detect(image, mock, hooks)])[0]

    def _fitted(self, motion: Motion, picture: Image.Image | None, size: tuple[int, int], opts: Options, mock: bool, hooks: Hooks) -> tuple[list[dict | None], bool | None]:
        """The poses on the picture that is made, and whether they were fitted to the character (None if that wasn't wanted)."""
        if opts.mode == "replace" or picture is None:
            # The video is cropped to the size of the result, by a few pixels unless another aspect was chosen.
            k = max(size[0] / motion.size[0], size[1] / motion.size[1])
            covered = (motion.size[0] * k, motion.size[1] * k)
            shift = ((covered[0] - size[0]) / 2, (covered[1] - size[1]) / 2)

            def move(p):
                return p and [(p[0] * covered[0] - shift[0]) / size[0], (p[1] * covered[1] - shift[1]) / size[1]]

            return [p and {key: [move(q) for q in points] for key, points in p.items() if points} for p in motion.people], None
        body = self.character(picture, mock, hooks) if opts.retarget != "off" else None
        fit = Retarget(opts.retarget, motion.people, motion.size, body, size)
        return [fit(p) for p in motion.people], fit.matched if opts.retarget != "off" else None

    # ------------------------------------------------------------------ operations

    def preview(self, video: Path, image: Image.Image | None, opts: Options, hooks: Hooks, variant: str | None = None) -> Result:
        """Only the motion, drawn over the character (or the video), to see whether it fits before making the video."""
        mock = self._is_mock(variant)
        motion = self.motion(video, opts, hooks, mock)
        over_video = opts.mode == "replace" or image is None
        size = output_size(opts, motion.size if over_video else image.size)
        picture = None if over_video else place(image, size, crop=True)
        people, matched = self._fitted(motion, picture, size, opts, mock, hooks)
        self._release_detector()
        frames = read_frames(motion.video, motion.fps, size, motion.start, motion.frames) if over_video else itertools.repeat(picture)
        target = hooks.folder / "motion.mp4"
        with VideoWriter(target, motion.fps, crf=20) as writer:
            for i, (person, frame) in enumerate(zip(people, frames)):
                hooks.check()
                if opts.mode == "replace":
                    mask = pose.person_mask(person, size, opts.mask_shape, opts.mask_margin)
                    frame = Image.composite(Image.blend(frame, Image.new("RGB", size, (255, 60, 60)), 0.35), frame, mask)
                else:
                    frame = Image.blend(frame, Image.new("RGB", size), 0.55)
                writer.write(pose.draw(person, size, opts.hands, onto=frame, bold=2))
                hooks.progress(i + 1, motion.frames)
        return Result(target, info=self._info(motion, size, matched))

    def animate(self, video: Path, image: Image.Image, prompt: str, negative_prompt: str, opts: Options, hooks: Hooks, variant: str | None = None) -> Result:
        mock = self._is_mock(variant)
        replace = opts.mode == "replace"
        motion = self.motion(video, opts, hooks, mock)
        size = output_size(opts, motion.size if replace else image.size)
        # Someone who is put into a video must be seen completely; a picture that comes to life fills the frame.
        picture = place(image, size, crop=not replace)
        people, matched = self._fitted(motion, picture, size, opts, mock, hooks)
        self._release_detector()

        chosen = self.load(variant, hooks)
        steps = opts.steps or STEPS[opts.fast]
        seed = opts.seed if opts.seed is not None else random.randrange(2**31)
        segments = plan(motion.frames, opts.segment_frames, opts.context_frames)
        total = steps * len(segments)
        hooks.check()
        if mock:
            from .mock import MockPreviewer as Preview
            from .mock import MockSampler as Make
        else:
            from .preview import Previewer as Preview

            Make = Sampler
            loras.apply(self.pipe, opts.adapters(), hooks.status)
            set_scheduler(self.pipe, opts.sampler, opts.shift)

        target, skeleton = hooks.folder / "video.mp4", hooks.folder / ".pose.mp4"
        frames = self._inputs(motion, people, size, opts)
        audio = (motion.video, motion.start) if opts.audio and motion.audio else None
        hooks.status("Reading the prompt and the character")
        try:
            with VideoWriter(target, motion.fps, audio) as writer, VideoWriter(skeleton, motion.fps, crf=20) as pose_writer:
                sampler = Make(self.pipe, picture, prompt.strip() or DEFAULT_PROMPT, negative_prompt.strip() or DEFAULT_NEGATIVE, size, steps, opts.guidance, seed, replace, opts.context_frames)
                previewer = Preview(self.pipe) if opts.preview else None
                kept: list[tuple] = []
                for number, seg in enumerate(segments):
                    name = f"Part {number + 1} of {len(segments)}" if len(segments) > 1 else "Making the video"
                    hooks.status(f"{name}: preparing")
                    kept = kept[len(kept) - seg.carried :] + list(itertools.islice(frames, seg.length - seg.carried))
                    missing = seg.length - len(kept)  # past the end, it plays backwards a little; that is cut off below
                    kept += list(itertools.islice(itertools.cycle(kept[-2::-1] or kept), missing))
                    poses, faces, backgrounds, masks = zip(*kept)
                    for p in poses[seg.carried : seg.length - missing]:
                        pose_writer.write(p)

                    def on_step(step, estimate, done=number * steps, name=name):
                        hooks.check()
                        hooks.status(name)
                        hooks.progress(done + step, total)
                        if previewer and step < steps:
                            hooks.preview(previewer(estimate(), motion.fps))

                    hooks.check()
                    made = sampler.segment(seg, list(poses), list(faces), list(backgrounds) if replace else None, list(masks) if replace else None, on_step)
                    for frame in made[: motion.frames - writer.frames]:
                        writer.write(Image.fromarray(frame))
                hooks.status("Saving")
        except Exception as e:
            if type(e).__name__ == "OutOfMemoryError":
                raise RuntimeError("The GPU ran out of memory. Choose 480p, fewer frames per segment, or a smaller model.") from e
            raise
        finally:
            if hasattr(self.pipe, "maybe_free_model_hooks"):
                self.pipe.maybe_free_model_hooks()
        info = self._info(motion, size, matched) | {"segments": len(segments), "segment_frames": segments[0].length, "steps": steps}
        return Result(target, seed, chosen.name, info, {"pose": skeleton})

    def _release_detector(self) -> None:
        """Its GPU memory is needed for the video, and it loads in a moment."""
        if self._detector is not None:
            self._detector = None
            free_memory()

    @staticmethod
    def _info(motion: Motion, size: tuple[int, int], matched: bool | None) -> dict:
        info = {"size": list(size), "fps": motion.fps, "frames": motion.frames, "seconds": round(motion.frames / motion.fps, 2), "missing": motion.frames - motion.found}
        return info | ({} if matched is None else {"fitted": matched})

    @staticmethod
    def _inputs(motion: Motion, people: list[dict | None], size: tuple[int, int], opts: Options) -> Iterator[tuple]:
        """What the model gets for each frame: skeleton, face, and for replace the background and the mask."""
        replace = opts.mode == "replace"
        frames = read_frames(motion.video, motion.fps, motion.size, motion.start, motion.frames) if opts.expressions or replace else itertools.repeat(None)
        box = None
        empty = pose.face_crop(None, None)
        black = Image.new("RGB", size)
        for person, original, frame in zip(people, motion.people, frames):
            skeleton = pose.draw(person, size, opts.hands)
            face = empty
            if opts.expressions:
                box = pose.face_box(original, motion.size) or box
                face = pose.face_crop(frame, box)
            background = mask = None
            if replace:
                mask = pose.person_mask(person, size, opts.mask_shape, opts.mask_margin)
                background = Image.composite(black, place(frame, size, crop=True), mask)
            yield skeleton, face, background, mask


__all__ = ["DEFAULT_NEGATIVE", "DEFAULT_PROMPT", "Engine", "Hooks", "Options", "Result", "Stopped", "output_size"]
