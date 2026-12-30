"""What the service does: reads the motion of a video, fits it onto a character and makes the video. Or makes one from a picture and a sentence.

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
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from PIL import Image

from . import face as faces
from . import clips, loras, pose
from .models import build_pipeline, free_memory
from .retarget import MODES as RETARGET
from .retarget import Retarget
from .sampler import MIN_FRAMES, SAMPLERS, TRAINED_FRAMES, Sampler, Stopped, plan, set_scheduler
from .variants import MOCK, Variant, get_variant
from .video import VideoWriter, export, probe, read_frames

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
CLIP_STEPS = {True: 4, False: 20}  # the same for image to video


def limited(default, low, high, description=""):
    return field(default=default, metadata={"min": low, "max": high, "description": description})


def choice(default, choices, description=""):
    return field(default=default, metadata={"choices": list(choices), "description": description})


def text(default, description=""):
    return field(default=default, metadata={"description": description})


class Checked:
    """What all options have in common."""

    def validate(self):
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


@dataclass
class Options(Checked):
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
    person_x: float | None = limited(None, 0, 1, "Instead of person: the one whose head is closest to this spot, together with person_y. Shares of the frame's width and height")
    person_y: float | None = limited(None, 0, 1, "See person_x")
    person_at: float | None = limited(None, 0, 36000, "When they are at that spot, in seconds of the video. Empty: at the start")
    smooth: float = limited(0.3, 0, 0.95, "Takes shaking out of the motion. High values also soften fast moves")
    hands: bool = text(True, "Follow the fingers too")
    expressions: bool = text(True, "Follow the face too")
    mask_shape: str = choice("box", pose.MASKS, "replace: what is painted anew. body keeps more of the background, box has more room for hair and clothes")
    mask_margin: float = limited(0.12, 0, 0.5, "replace: how far that reaches around the person, as a share of their height")
    # The face
    face_area: str = choice("face", faces.AREAS, "What is made anew when there is a picture of a face. head also takes the hair from it")
    face_margin: float = limited(0.08, 0, 0.5, "How far that reaches beyond it, as a share of the head's height")
    face_share: float = limited(0.45, 0.2, 0.8, "How much of the square that is made anew the head fills. Higher: more detail. Lower: the model sees more of what is around it")
    face_colour: bool = text(True, "Correct the small shift in colour that the model makes, so that the face goes with what is around it")
    keep_rest: bool = text(True, "Keep the parts of the video before start and after its end, unchanged")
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
        super().validate()
        if (self.person_x is None) != (self.person_y is None):
            raise ValueError("person_x and person_y go together")
        return self

    def spot(self, fps: float, start: float) -> tuple[int, float, float] | None:
        """Who to follow, for ``pose.follow``: the number of the frame, and where in it."""
        if self.person_x is None or self.person_y is None:
            return None
        return (max(0, round((self.person_at - start) * fps)) if self.person_at is not None else 0), self.person_x, self.person_y

    def adapters(self) -> dict[str, float]:
        out = {}
        if self.fast:
            out["fast"] = self.fast_strength
        if self.relight and self.mode == "replace":
            out["relight"] = self.relight_strength
        return out | {f"own/{name}": float(weight) for name, weight in self.loras.items()}


TRANSPARENT = {"auto": "If the picture is", "on": "Yes", "off": "No, put it on grey"}


@dataclass
class ClipOptions(Checked):
    """What can be set for image to video."""

    resolution: str = choice("480p", AREAS, "How many pixels a frame has. 720p takes about three times as long and more GPU memory")
    aspect: str = choice("auto", ASPECTS, "auto: that of the picture")
    width: int | None = limited(None, 256, 1280, "Instead of resolution and aspect, together with height. Rounded to 16")
    height: int | None = limited(None, 256, 1280, "Instead of resolution and aspect, together with width. Rounded to 16")
    seconds: float = limited(5.0, 0.25, 8, "How long the video is, at 16 frames per second. The model was trained with up to 5 seconds")
    loop: bool = text(False, "End where it starts, so that the video can be repeated without a jump")
    transparent: str = choice("auto", TRANSPARENT, "Keep what is around the picture's subject transparent, with Wan-Alpha. auto: when the picture is transparent")
    margin: float = limited(0.1, 0, 0.4, "For transparent pictures: how much empty room there is around the subject to move in, as a share of the size")
    fast: bool = text(True, "Use the Lightning LoRA: 4 steps instead of 20. Without it things move more, and it takes about ten times as long")
    steps: int | None = limited(None, 2, 60, "Empty: 4 in fast mode, 20 otherwise")
    guidance: float | None = limited(None, 1, 10, "How strictly to follow the prompt. Everything over 1 takes twice as long, and is not meant for fast mode. Empty: 1 in fast mode, 3.5 otherwise")
    shift: float = limited(5.0, 1, 12, "Higher: more steps for the movement. Lower: more for details")
    sampler: str = choice("euler", SAMPLERS)
    seed: int | None = limited(None, 0, 2**31 - 1, "Empty: a random one")
    fast_strength: float = limited(1.0, 0, 2, "The strength of the fast mode's LoRA")
    preview: bool = text(True, "Show what the video looks like while it is being made")
    loras: dict = field(default_factory=dict, metadata={"description": "Your own LoRAs and their strengths, as JSON: {\"name\": 0.8}. Those with high or low in their name are only used by that half of the model. See /api/loras"})

    def adapters(self, stage: str, transparent: bool) -> dict[str, float]:
        """The LoRAs for one of the two denoisers."""
        out = {f"transparent:{stage}": 1.0} if transparent else {}
        if self.fast:
            out[f"fast_clip:{stage}"] = self.fast_strength
        return out | {f"own/{name}": float(weight) for name, weight in self.loras.items() if loras.stage(name) in (None, stage)}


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
    video: Path | None
    seed: int | None = None
    variant: str | None = None
    info: dict = field(default_factory=dict)
    extras: dict[str, Path] = field(default_factory=dict)


def output_size(opts: Options | ClipOptions, source: tuple[int, int]) -> tuple[int, int]:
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


def place(image: Image.Image, size: tuple[int, int], crop: bool, pixel_art: bool = False) -> Image.Image:
    """The picture in another size: it fills it and loses its edges, or all of it is in and the rest is black."""
    image = flatten(image)
    k = (max if crop else min)(size[0] / image.width, size[1] / image.height)
    scaled = image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), clips.filter_for(image, k) if pixel_art else Image.Resampling.LANCZOS)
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
    first: int | None = None  # the number of its first frame, if the frames are counted from the start of the video

    @property
    def frames(self) -> int:
        return len(self.people)

    @property
    def found(self) -> int:
        return sum(p is not None for p in self.people)


@contextmanager
def explained(full: str):
    """Says what to do when the GPU's memory is full."""
    try:
        yield
    except Exception as e:
        if type(e).__name__ == "OutOfMemoryError":
            raise RuntimeError(full) from e
        raise


class NoFace(ValueError):
    def __init__(self):
        super().__init__("No face was found in this part of the video.")


class Engine:
    def __init__(self, variant: str | None = None, offload: str = "auto"):
        self.default_variant = variant
        self.offload = offload
        self.variant: Variant | None = None
        self.pipe = None
        self.clips = None  # the model for image to video, instead of the one above
        self._detector = None
        self._poses: OrderedDict[tuple, list[dict]] = OrderedDict()  # small, and slow to find

    # ------------------------------------------------------------------ models

    @property
    def loaded(self) -> list[str]:
        return ([self.variant.name] if self.variant else []) + ([f"image to video {self.clips.variant.name}"] if self.clips else []) + (["pose detector"] if self._detector else [])

    def load(self, name: str | None, hooks: Hooks) -> Variant:
        variant = get_variant(name or self.default_variant)
        if self.variant is not variant:
            self.unload()
            started = time.time()
            self.pipe = object() if variant is MOCK else build_pipeline(variant, self.offload, hooks.status)
            self.variant = variant
            hooks.status(f"Loaded {variant.label} in {time.time() - started:.0f} s")
        return variant

    def load_clips(self, name: str | None, hooks: Hooks) -> Variant:
        variant = get_variant(name or self.default_variant)
        if self.clips is None or self.clips.variant is not variant:
            self.unload()
            if variant is MOCK:
                from .mock import MockClips as Make
            else:
                Make = clips.Clips
            self.clips = Make(variant, hooks.status)
        return variant

    def unload(self) -> dict:
        names = self.loaded
        self.pipe = self.variant = self.clips = self._detector = None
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

    def motion(self, video: Path, opts: Options, hooks: Hooks, mock: bool, whole: bool = False) -> Motion:
        """Finds the poses. They are remembered, so making another video with the same motion starts right away.

        ``whole``: the frames are those of the whole video, in its own size and frame rate, and ``first`` says which is the first one used."""
        info = probe(video)
        k = min(1.0, (3840 if whole else 1920) / max(info.width, info.height))  # 4K has nothing to add to a motion
        size = (round(info.width * k / 2) * 2, round(info.height * k / 2) * 2)
        fps = output_fps(opts, info.fps) if opts.fps or not whole else round(min(60.0, max(1.0, info.fps)), 3)
        first = round(opts.start * fps) if whole else None
        limit = min(MAX_FRAMES, max(1, round(opts.seconds * fps))) if opts.seconds else MAX_FRAMES
        with open(video, "rb") as f:
            key = (hashlib.file_digest(f, "sha256").hexdigest(), fps, opts.start, limit, mock, whole)
        poses = self._poses.get(key)
        if poses is None:
            expected = min(limit, max(1, round((info.duration - opts.start) * fps))) if info.duration else 0
            poses = []
            frames = itertools.islice(read_frames(video, fps, size), first, first + limit) if whole else read_frames(video, fps, size, opts.start, limit)
            for frame in frames:
                hooks.check()
                poses.append(self._detect(frame, mock, hooks))
                if len(poses) % 10 == 1:
                    hooks.status(f"Reading the motion: frame {len(poses)}{f' of {expected}' if expected >= len(poses) else ''}")
            if not poses:
                raise ValueError("This part of the video has no frames.")
            self._poses[key] = poses
            while len(self._poses) > 8:
                self._poses.popitem(last=False)
        self._poses.move_to_end(key)
        people = pose.steady(pose.follow(poses, opts.person, opts.spot(fps, opts.start)), opts.smooth, fps)
        if not any(people):
            raise NoFace if whole else ValueError("Nobody was found in this part of the video. It has to show a person, at least from the waist up.")
        return Motion(video, size, fps, opts.start, people, info.audio, first)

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

    def animate(self, video: Path, image: Image.Image, prompt: str, negative_prompt: str, opts: Options, hooks: Hooks, variant: str | None = None, face: Image.Image | None = None) -> Result:
        """``face``: a picture of the character's face. The faces of the video are then made again from it, in a second pass."""
        mock = self._is_mock(variant)
        replacing = opts.mode == "replace"
        motion = self.motion(video, opts, hooks, mock)
        size = output_size(opts, motion.size if replacing else image.size)
        # Someone who is put into a video must be seen completely; a picture that comes to life fills the frame.
        picture = place(image, size, crop=not replacing)
        people, matched = self._fitted(motion, picture, size, opts, mock, hooks)
        self._release_detector()

        chosen = self.load(variant, hooks)
        steps = opts.steps or STEPS[opts.fast]
        seed = opts.seed if opts.seed is not None else random.randrange(2**31)
        segments = plan(motion.frames, opts.segment_frames, opts.context_frames)
        total = steps * len(segments)
        hooks.check()
        target, skeleton = hooks.folder / "video.mp4", hooks.folder / ".pose.mp4"
        audio = (motion.video, motion.start) if opts.audio and motion.audio else None
        # The second pass needs about as long as the first one.
        first = replace(hooks, progress=lambda step, _: hooks.progress(step, 2 * total)) if face else hooks
        with self._sampling(mock, opts, opts.adapters(), hooks):
            with VideoWriter(target, motion.fps, audio) as writer, VideoWriter(skeleton, motion.fps, crf=20) as pose_writer:
                sampler = self._sampler(mock, picture, prompt, negative_prompt, size, steps, seed, replacing, opts, hooks)
                inputs = self._inputs(motion, people, size, opts)
                for given, frame in self._made(sampler, inputs, segments, replacing, steps, 0, total, motion.fps, mock, opts, first):
                    pose_writer.write(given[0])
                    writer.write(frame)
                hooks.status("Saving")
        info = self._info(motion, size, matched) | {"segments": len(segments), "segment_frames": segments[0].length, "steps": steps}
        extras = {"pose": skeleton}
        if face:
            before = target.replace(hooks.folder / ".before.mp4")
            # The character's head is where the skeleton's was.
            at, spot = next((i, q) for i, p in enumerate(people) if p for q in p["body"] if q)
            again = replace(opts, start=0.0, seconds=None, fps=motion.fps, person_x=spot[0], person_y=spot[1], person_at=at / motion.fps, seed=seed)
            crops = self._expressions(motion) if opts.expressions else itertools.repeat(pose.face_crop(None, None))
            second = replace(hooks, progress=lambda step, all_: hooks.progress(total + round(step / max(1, all_) * total), 2 * total))
            try:
                info["face"] = self.face(before, face, prompt, negative_prompt, again, second, variant, crops).info["face"]
                extras["before"] = before
            except NoFace as e:  # no reason to lose the video
                log.warning("The face was left as it is: %s", e)
                info["face"] = None
                before.replace(target)
        return Result(target, seed, chosen.name, info, extras)

    def clip(self, image: Image.Image, last: Image.Image | None, prompt: str, negative_prompt: str, opts: ClipOptions, hooks: Hooks, variant: str | None = None) -> Result:
        """A video that starts with ``image``, and ends with ``last`` if there is one."""
        if last and opts.loop:
            raise ValueError("A video that repeats ends as it starts, so it can't have another last picture")
        size = output_size(opts, image.size)
        transparent = opts.transparent == "on" or (opts.transparent == "auto" and clips.is_transparent(image))

        pictures = [image, *([last] if last else [])]
        pictures = clips.cut_out(pictures, size, opts.margin) if transparent else [place(p, size, crop=True, pixel_art=True) for p in pictures]
        first, end = pictures[0], pictures[-1] if last or opts.loop else None
        steps = opts.steps or CLIP_STEPS[opts.fast]
        guidance = opts.guidance if opts.guidance is not None else 1.0 if opts.fast else 3.5
        seed = opts.seed if opts.seed is not None else random.randrange(2**31)
        words = prompt.strip() or clips.DEFAULT_PROMPT
        if transparent:
            words = clips.ALPHA_PROMPT + words
        count = clips.frame_count(opts.seconds)

        def on_step(step: int, preview: Callable[[], bytes]) -> None:
            hooks.check()
            hooks.status("Making the video")
            hooks.progress(step, steps)
            if opts.preview and step < steps:
                hooks.preview(preview())

        chosen = self.load_clips(variant, hooks)
        hooks.check()
        with explained("The GPU ran out of memory. Choose 480p, a shorter video, or a smaller model."):
            frames = self.clips.make(first, end, words, negative_prompt.strip() or DEFAULT_NEGATIVE, count, steps, guidance, opts.shift, opts.sampler, seed,
                                     lambda stage: opts.adapters(stage, transparent), hooks.status, on_step)
        hooks.status("Saving")
        if opts.loop:
            frames = frames[:-1]  # it is the first one again
        # A transparent video is kept without any loss, to make the other formats from. Browsers play the WebM.
        target, kept = hooks.folder / ("video.webm" if transparent else "video.mp4"), hooks.folder / ".frames.mkv"
        with VideoWriter(kept if transparent else target, clips.FPS, alpha=transparent) as writer:
            for frame in frames:
                writer.write(Image.fromarray(frame))
        if transparent:
            export(kept, target, "webm", alpha=True)
        info = {"size": list(size), "fps": clips.FPS, "frames": len(frames), "seconds": round(len(frames) / clips.FPS, 2), "steps": steps, "transparent": transparent}
        return Result(target, seed, chosen.name, info, {"frames": kept} if transparent else {})

    def face(self, video: Path, face: Image.Image, prompt: str, negative_prompt: str, opts: Options, hooks: Hooks, variant: str | None = None, expressions: Iterator[Image.Image] | None = None) -> Result:
        """The same video, with the face of someone in it made anew after a picture.

        ``expressions``: what the face does in each frame, if that isn't to be read from the video."""
        mock = self._is_mock(variant)
        motion, squares, side = self._heads(video, opts, hooks, mock)
        hooks.status("Looking at the face")
        face = flatten(face)
        picture, found = faces.portrait(face, pose.follow([self._detect(face, mock, hooks)])[0], side, opts.face_share)
        self._release_detector()

        chosen = self.load(variant, hooks)
        steps = opts.steps or STEPS[opts.fast]
        seed = opts.seed if opts.seed is not None else random.randrange(2**31)
        parts = faces.spans([s is not None for s in squares], motion.fps)
        plans = [plan(b - a, opts.segment_frames, opts.context_frames) for a, b in parts]
        total = steps * sum(map(len, plans))
        hooks.check()

        def originals():
            frames = read_frames(motion.video, motion.fps, motion.size)
            return frames if opts.keep_rest else itertools.islice(frames, motion.first, motion.first + motion.frames)

        def inputs():
            """What the model gets for each frame in which the head can be seen."""
            nonlocal expressions
            expressions = expressions or (self._expressions(motion) if opts.expressions else itertools.repeat(pose.face_crop(None, None)))
            frames = itertools.islice(read_frames(motion.video, motion.fps, motion.size), motion.first, None)
            black = Image.new("RGB", (side, side))
            for person, at, expression, frame in zip(motion.people, squares, expressions, frames):
                if at is None:
                    continue
                person = at.inside(person, motion.size)
                before = faces.cut(frame, at, side)
                mask = faces.area(person, side, opts.face_area, opts.face_margin)
                yield pose.draw(person, (side, side), opts.hands), expression, Image.composite(black, before, mask), mask, before, at

        target = hooks.folder / "video.mp4"
        audio = (motion.video, 0.0 if opts.keep_rest else motion.first / motion.fps) if opts.audio and motion.audio else None
        offset = motion.first if opts.keep_rest else 0
        with self._sampling(mock, opts, replace(opts, mode="replace").adapters(), hooks), VideoWriter(target, motion.fps, audio) as writer:
            frames, given, done = originals(), inputs(), 0
            for (a, b), segments in zip(parts, plans):
                for frame in itertools.islice(frames, a + offset - writer.frames):
                    writer.write(frame)
                # Every part starts from the picture again, so that nothing drifts away from it.
                sampler = self._sampler(mock, picture, prompt, negative_prompt, (side, side), steps, seed, True, opts, hooks)
                paste = faces.Paste(opts.face_colour)
                own = itertools.islice(given, b - a)
                for (_, _, _, mask, before, at), made in self._made(sampler, own, segments, True, steps, done, total, motion.fps, mock, opts, hooks, "Making the face"):
                    writer.write(paste(next(frames), made, at, mask, before))
                done += steps * len(segments)
            for frame in frames:
                hooks.check()
                writer.write(frame)
            hooks.status("Saving")
        info = self._info(motion, motion.size, None) | {"segments": sum(map(len, plans)), "steps": steps, "face": self._about(squares, side, found)}
        return Result(target, seed, chosen.name, info)

    def face_preview(self, video: Path, opts: Options, hooks: Hooks, variant: str | None = None) -> Result:
        """Only what ``face`` would make anew, in red, to see whether it is the right one."""
        import cv2
        import numpy as np

        mock = self._is_mock(variant)
        motion, squares, side = self._heads(video, opts, hooks, mock)
        self._release_detector()
        target = hooks.folder / "motion.mp4"
        frames = itertools.islice(read_frames(motion.video, motion.fps, motion.size), motion.first, None)
        paste = faces.Paste(colour=False)
        with VideoWriter(target, motion.fps, crf=20) as writer:
            for i, (person, at, frame) in enumerate(zip(motion.people, squares, frames)):
                hooks.check()
                if at is not None:
                    before = faces.cut(frame, at, side)
                    red = Image.blend(before, Image.new("RGB", before.size, (255, 60, 60)), 0.45)
                    pixels = np.array(paste(frame, red, at, faces.area(at.inside(person, motion.size), side, opts.face_area, opts.face_margin), before))
                    cv2.rectangle(pixels, (round(at.x), round(at.y)), (round(at.x + at.side), round(at.y + at.side)), (255, 255, 255), max(1, max(motion.size) // 640))
                    frame = Image.fromarray(pixels)
                writer.write(frame)
                hooks.progress(i + 1, motion.frames)
        return Result(target, info=self._info(motion, motion.size, None) | {"face": self._about(squares, side)})

    def find_faces(self, image: Image.Image, hooks: Hooks, variant: str | None = None) -> Result:
        """Where the heads in a picture are."""
        found = faces.boxes(self._detect(flatten(image), self._is_mock(variant), hooks))
        self._release_detector()
        return Result(None, info={"faces": found})

    def _heads(self, video: Path, opts: Options, hooks: Hooks, mock: bool) -> tuple[Motion, list, int]:
        """The person, the square around their head in each frame, and the size it is made in."""
        motion = self.motion(video, opts, hooks, mock, whole=True)
        squares = faces.track(motion.people, motion.size, motion.fps, opts.face_share)
        if not any(squares):
            raise NoFace
        return motion, squares, output_size(Options(resolution=opts.resolution), (1, 1))[0]

    @staticmethod
    def _about(squares: list, side: int, found: bool | None = None) -> dict:
        seen = [s.side for s in squares if s]
        return {"frames": len(seen), "made_at": side, "pixels": round(sum(seen) / len(seen))} | ({} if found is None else {"found": found})

    # ------------------------------------------------------------------ making frames

    @contextmanager
    def _sampling(self, mock: bool, opts: Options, adapters: dict[str, float], hooks: Hooks):
        """The model as the options want it, and what its errors mean."""
        try:
            with explained("The GPU ran out of memory. Choose 480p, fewer frames per segment, or a smaller model."):
                if not mock:
                    loras.apply(self.pipe, adapters, hooks.status)
                    set_scheduler(self.pipe, opts.sampler, opts.shift)
                yield
        finally:
            if hasattr(self.pipe, "maybe_free_model_hooks"):
                self.pipe.maybe_free_model_hooks()

    def _sampler(self, mock: bool, picture: Image.Image, prompt: str, negative_prompt: str, size: tuple[int, int], steps: int, seed: int, replacing: bool, opts: Options, hooks: Hooks):
        hooks.status("Reading the prompt and the character")
        if mock:
            from .mock import MockSampler as Make
        else:
            Make = Sampler
        return Make(self.pipe, picture, prompt.strip() or DEFAULT_PROMPT, negative_prompt.strip() or DEFAULT_NEGATIVE, size, steps, opts.guidance, seed, replacing, opts.context_frames)

    def _made(self, sampler, inputs: Iterator[tuple], segments: list, replacing: bool, steps: int, done: int, total: int, fps: float, mock: bool, opts: Options, hooks: Hooks,
              what: str = "Making the video") -> Iterator[tuple[tuple, Image.Image]]:
        """Each of the inputs (skeleton, face, background, mask, ...) and the frame that was made from it."""
        if mock:
            from .mock import MockPreviewer as Preview
        else:
            from .preview import Previewer as Preview
        previewer = Preview(self.pipe) if opts.preview else None
        kept: list[tuple] = []
        for number, seg in enumerate(segments):
            name = f"{what}: part {number + 1} of {len(segments)}" if len(segments) > 1 else what
            hooks.status(f"{name}: preparing")
            kept = kept[len(kept) - seg.carried :] + list(itertools.islice(inputs, seg.length - seg.carried))
            missing = seg.length - len(kept)  # past the end, it plays backwards a little; that is cut off below
            kept += list(itertools.islice(itertools.cycle(kept[-2::-1] or kept), missing))
            poses, expressions, backgrounds, masks = zip(*(k[:4] for k in kept))

            def on_step(step, estimate, before=done + number * steps, name=name):
                hooks.check()
                hooks.status(name)
                hooks.progress(before + step, total)
                if previewer and step < steps:
                    hooks.preview(previewer(estimate(), fps))

            hooks.check()
            made = sampler.segment(seg, list(poses), list(expressions), list(backgrounds) if replacing else None, list(masks) if replacing else None, on_step)
            for given, frame in zip(kept[seg.carried : seg.length - missing], made):
                yield given, Image.fromarray(frame)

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
    def _expressions(motion: Motion) -> Iterator[Image.Image]:
        """The face of the person in each frame, for the model to read its expression from."""
        frames = read_frames(motion.video, motion.fps, motion.size, motion.start, motion.frames) if motion.first is None else read_frames(motion.video, motion.fps, motion.size)
        box = None
        for person, frame in zip(motion.people, itertools.islice(frames, motion.first, None)):
            box = pose.face_box(person, motion.size) or box
            yield pose.face_crop(frame, box)

    def _inputs(self, motion: Motion, people: list[dict | None], size: tuple[int, int], opts: Options) -> Iterator[tuple]:
        """What the model gets for each frame: skeleton, face, and for replace the background and the mask."""
        replacing = opts.mode == "replace"
        frames = read_frames(motion.video, motion.fps, motion.size, motion.start, motion.frames) if replacing else itertools.repeat(None)
        expressions = self._expressions(motion) if opts.expressions else itertools.repeat(pose.face_crop(None, None))
        black = Image.new("RGB", size)
        for person, expression, frame in zip(people, expressions, frames):
            background = mask = None
            if replacing:
                mask = pose.person_mask(person, size, opts.mask_shape, opts.mask_margin)
                background = Image.composite(black, place(frame, size, crop=True), mask)
            yield pose.draw(person, size, opts.hands), expression, background, mask


__all__ = ["ClipOptions", "DEFAULT_NEGATIVE", "DEFAULT_PROMPT", "Engine", "Hooks", "Options", "Result", "Stopped", "output_size"]
