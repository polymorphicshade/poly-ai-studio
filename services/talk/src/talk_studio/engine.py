"""The models, and which of them is on the GPU.

SoulX-FlashHead makes a picture speak: https://github.com/Soul-AILab/SoulX-FlashHead (Apache 2.0). It makes about a second of video at
a time, from the picture, the last frames before and the last eight seconds of sound. So it can go on for as long as it likes, and the
first second can be shown while the next one is made. For faces in videos there is another one: see lips.py.

``Engine`` does one thing at a time. All of its methods block: call them in a thread.
"""

from __future__ import annotations

import ctypes
import gc
import logging
import sys
import threading
import types
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np
from PIL import Image

from .lips import Lips

if TYPE_CHECKING:
    from .film import Film

log = logging.getLogger("uvicorn.error")

SIDE, FPS, RATE = 512, 25, 16000  # what the model was trained with: the size of the picture, frames per second, and samples of sound per second
WINDOW, HEARS = 33, 8             # the frames it makes at once, some of which it has already shown, and the seconds of sound it listens to for them
RAM_MARGIN_GB = 4                 # left for everything else on the computer when a model waits in RAM
FULL = "The GPU is out of memory. Press Unload models, or close other programs that use the GPU"  # other services look for "out of memory"

Report = Callable[[str], None]


@dataclass(frozen=True)
class Source:
    """A part of a model on Hugging Face."""

    repo: str
    revision: str
    files: tuple[str, ...]
    needs: tuple[str, ...]    # the large ones, which come last when it downloads


def _flash(*files: str) -> tuple[Source, ...]:
    return (Source("Soul-AILab/SoulX-FlashHead-1_3B", "74d81686a7bd750b276ec1ade295bc4077c5868a", tuple(f"{f.split('/')[0]}/*" for f in files), files),
            # Turns sound into what the model understands.
            Source("facebook/wav2vec2-base-960h", "22aad52d435eb6dbaf354bdad9b0da84ce7d6156", ("config.json", "preprocessor_config.json", "model.safetensors"), ("model.safetensors",)))


@dataclass(frozen=True)
class Quality:
    name: str
    label: str
    title: str                # of the model, for people
    description: str
    kind: str                 # what FlashHead calls it
    sources: tuple[Source, ...]
    download_gb: float
    live: bool                # fast enough to be watched while it is made
    compiled: bool            # whether that is worth the minutes it takes: see Engine._build


QUALITIES = {q.name: q for q in (
    Quality("best", "Best", "FlashHead Best", "The mouth, the teeth and the likeness are clearest. The video is there when all of it is made, which takes several times as long as it plays",
            "pro", _flash("Model_Pro/diffusion_pytorch_model.safetensors", "VAE_Wan/Wan2.1_VAE.pth"), 6.9, False, False),
    Quality("live", "Live", "FlashHead Live", "Softer, with less exact teeth, but made faster than it plays: the face starts to speak at once. For assistants",
            "lite", _flash("Model_Lite/diffusion_pytorch_model.safetensors", "VAE_LTX/diffusion_pytorch_model.safetensors"), 8.2, True, True),
)}
VIDEO = Quality("video", "In a video", "MuseTalk", "Only the mouth is made anew, in every frame of the video", "", (
    Source("TMElyralab/MuseTalk", "b32b9e5e6dcb70f4c9206ca35d094a6e9eec5975", ("musetalkV15/*",), ("musetalkV15/unet.pth",)),
    Source("stabilityai/sd-vae-ft-mse", "31f26fdeee1355a5c34592e401dd41e45d25a493", ("config.json", "diffusion_pytorch_model.safetensors"), ("diffusion_pytorch_model.safetensors",)),
    Source("openai/whisper-tiny", "169d4a4341b33bc18d8881c4b69c2e104e1cc0af", ("config.json", "preprocessor_config.json", "model.safetensors"), ("model.safetensors",)),
), 3.9, True, False)
MODELS = QUALITIES | {VIDEO.name: VIDEO}


class Stopped(Exception):
    """The work was cancelled."""


def is_downloaded(quality: Quality) -> bool:
    """Whether all of it is there. A download that was cut off has only some of the files."""
    from huggingface_hub import try_to_load_from_cache

    return all(isinstance(try_to_load_from_cache(s.repo, file, revision=s.revision), str) for s in quality.sources for file in s.needs)


def download(quality: Quality, report: Report) -> list[str]:
    """The folder of each source."""
    from huggingface_hub import snapshot_download

    if not is_downloaded(quality):
        report(f"Downloading {quality.title} ({quality.download_gb:g} GB, once)")
    return [snapshot_download(s.repo, revision=s.revision, allow_patterns=list(s.files)) for s in quality.sources]


def available_ram_gb(file: str = "/proc/meminfo") -> float | None:
    """The RAM that can still be used, all apps included. None where there is no such file (Windows)."""
    try:
        with open(file, encoding="ascii") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("MemAvailable:")) / 1024**2
    except (OSError, ValueError, StopIteration):
        return None


def _tidy() -> None:
    """Gives freed memory back to the system."""
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_available() and torch.cuda.is_initialized():
        torch.cuda.empty_cache()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)  # glibc keeps it otherwise
        except (OSError, AttributeError):
            pass


def _flashhead() -> Any:
    """FlashHead's own code, which the Dockerfile puts on the path.

    It can also share its work between several GPUs, and look for faces. Neither is used here. It imports the packages for
    that all the same, so they are replaced with something empty instead of being installed."""
    unused = {"xfuser": [], "xfuser.core": [], "xfuser.core.distributed": ["get_sequence_parallel_rank", "get_sequence_parallel_world_size", "get_sp_group"],
              "xfuser.core.long_ctx_attention": ["xFuserLongContextAttention"], "flash_head.utils.facecrop": ["process_image"]}
    for name, things in unused.items():
        module = types.ModuleType(name)
        for thing in things:
            setattr(module, thing, None)
        sys.modules.setdefault(name, module)
    from flash_head.src.pipeline import flash_head_pipeline

    return flash_head_pipeline


class Engine:
    """``keep_in_ram``: a model that leaves the GPU waits in RAM if there is room, and doesn't have to be loaded and compiled again."""

    def __init__(self, keep_in_ram: bool = True, compile: bool = True):
        self.keep_in_ram, self.compile = keep_in_ram, compile
        self.on_gpu: str | None = None        # the name of the quality
        self._pipes: dict[str, Any] = {}      # those in RAM too
        self._compiled: set[str] = set()      # those that have run
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    @property
    def loaded(self) -> list[str]:
        """What is on the GPU, for people."""
        return [MODELS[self.on_gpu].title] if self.on_gpu else []

    # ------------------------------------------------------------------ memory

    def load(self, name: str, report: Report) -> None:
        with self._lock, self._readable():
            self._load(MODELS[name], report)

    def unload(self) -> list[str]:
        """Waits for running work."""
        with self._lock:
            was = self.loaded
            self._clear_gpu()
            return was

    def _load(self, quality: Quality, report: Report) -> Any:
        if self.on_gpu == quality.name:
            return self._pipes[quality.name]
        self._clear_gpu()
        if pipe := self._pipes.get(quality.name):
            report("Moving the model back to the GPU")
            self.on_gpu = quality.name  # first, so that it is cleared away if there isn't enough room for all of it
            self._move(pipe, "cuda")
            return pipe
        folders = download(quality, report)
        report(f"Loading {quality.title}")
        pipe = self._pipes[quality.name] = self._build(quality, *folders)
        self.on_gpu = quality.name
        _tidy()
        return pipe

    def _build(self, quality: Quality, folder: str, *more: str) -> Any:
        if quality is VIDEO:
            return Lips(folder, *more)
        module = _flashhead()
        # Compiling takes minutes. It is what makes the Live model fast enough, but a finished video rarely wins the time back.
        module.COMPILE_MODEL = module.COMPILE_VAE = self.compile and quality.compiled
        return module.FlashHeadPipeline(checkpoint_dir=folder, model_type=quality.kind, wav2vec_dir=more[0], device="cuda")

    @staticmethod
    def _parts(pipe: Any) -> list[Any]:
        return pipe.parts if isinstance(pipe, Lips) else [pipe.model, pipe.vae.model, pipe.audio_encoder]

    def _move(self, pipe: Any, device: str) -> None:
        # This keeps the parameters and only changes where their numbers are, so what was compiled still fits.
        for part in self._parts(pipe):
            part.to(device)

    def _clear_gpu(self) -> None:
        name, self.on_gpu = self.on_gpu, None
        if not name:
            return
        pipe = self._pipes[name]
        size = sum(p.numel() * p.element_size() for part in self._parts(pipe) for p in part.parameters()) / 1024**3
        room = available_ram_gb()
        if self.keep_in_ram and (room is None or room > size + RAM_MARGIN_GB):
            self._move(pipe, "cpu")
        else:
            del self._pipes[name]
            self._compiled.discard(name)
            self._move(pipe, "meta")  # nowhere: frees the memory now, even if something still holds on to the model
        _tidy()

    @contextmanager
    def _readable(self) -> Iterator[None]:
        """Says in words when the GPU is full, and leaves nothing half loaded there."""
        try:
            yield
        except Exception as e:
            if type(e).__name__ != "OutOfMemoryError" and "out of memory" not in str(e):
                raise
            e.__traceback__ = None  # it holds on to what was being calculated
            self._clear_gpu()
            _tidy()  # also what was only half loaded
            raise RuntimeError(FULL) from None

    # ------------------------------------------------------------------ speaking

    def speak(self, name: str, picture: Path, sound: np.ndarray, seed: int, report: Report, stopped: Callable[[], bool]) -> Iterator[np.ndarray]:
        """The video, about a second at a time: frames, height, width, red green blue, from 0 to 255. The last piece is longer than the sound.

        ``picture``: square. ``sound``: one channel with ``RATE`` samples per second, from -1 to 1. Silence makes a face that only looks and blinks."""
        with self._lock, self._readable():
            pipe = self._load(QUALITIES[name], report)
            if stopped():
                raise Stopped
            known = pipe.config.vae_stride[0] + 1  # the first frames of each piece are the last ones of the piece before
            samples = (WINDOW - known) * RATE // FPS
            first = name not in self._compiled and self.compile and QUALITIES[name].compiled
            report("Getting the model ready for this GPU. This takes a few minutes the first time, and about one after a restart" if first else "Making the video")
            pipe.prepare_params(cond_image_path_or_dir=str(picture), target_size=(SIDE, SIDE), frame_num=WINDOW, motion_frames_num=known,
                                sampling_steps=4, seed=seed, shift=5, color_correction_strength=1.0)
            heard = np.zeros(HEARS * RATE, np.float32)
            for start in range(0, len(sound), samples):
                if stopped():
                    raise Stopped
                new = sound[start:start + samples]
                heard = np.concatenate([heard[samples:], new, np.zeros(samples - len(new), np.float32)])
                frames = self._piece(pipe, heard)[known:]
                self._compiled.add(name)
                report("Making the video")
                yield frames

    def redraw(self, film: Film, sound: np.ndarray, count: int, report: Report, stopped: Callable[[], bool]) -> Iterator[tuple[list[int], list[np.ndarray], list[np.ndarray | None]]]:
        """The same for a face in a video, whose mouth is made anew: the numbers of the frames, the frames, and the faces to put into them,
        for ``count`` frames in all, about a second at a time. Where no face can be seen, there is None."""
        with self._lock, self._readable():
            lips = self._load(VIDEO, report)
            if stopped():
                raise Stopped
            report("Making the video")
            heard = lips.hear(sound, count)
            with closing(film.frames()) as frames:
                for start in range(0, count, FPS):
                    if stopped():
                        raise Stopped
                    numbers = [film.number(n) for n in range(start, min(count, start + FPS))]
                    shown = list(islice(frames, len(numbers)))
                    speak = [i for i, n in enumerate(numbers) if film.speaks(n)]
                    made: list[np.ndarray | None] = [None] * len(numbers)
                    if speak:
                        known = film.known([numbers[i] for i in speak], [shown[i] for i in speak], lips.learn)
                        for i, face in zip(speak, lips.draw(known, heard[[start + i for i in speak]])):
                            made[i] = face
                    yield numbers, shown, made

    @staticmethod
    def _piece(pipe: Any, heard: np.ndarray) -> np.ndarray:
        """The frames that belong to the end of what is heard. Each one gets the sound of the two before and after it as well."""
        import torch

        with torch.no_grad():
            sounds = pipe.preprocess_audio(heard, sr=RATE, fps=FPS)
            end = sounds.shape[0]
            around = torch.arange(end - WINDOW, end)[:, None] + torch.arange(-2, 3)
            video = pipe.generate(sounds[around.clamp(0, end - 1)][None].contiguous())
            return ((video.permute(1, 2, 3, 0) + 1) * 127.5).clamp(0, 255).round().to(torch.uint8).cpu().numpy()


class MockEngine(Engine):
    """Opens a black mouth as wide as the sound is loud."""

    def _load(self, quality: Quality, report: Report) -> Any:
        self.on_gpu = quality.name

    def _clear_gpu(self) -> None:
        self.on_gpu = None

    def speak(self, name, picture, sound, seed, report, stopped):
        with self._lock:
            self._load(QUALITIES[name], report)
            report("Making the video")
            face = np.asarray(Image.open(picture).convert("RGB").resize((SIDE, SIDE)))
            step = RATE // FPS
            for start in range(0, len(sound), step * FPS):
                if stopped():
                    raise Stopped
                frames = np.repeat(face[None], FPS, 0)
                for i, frame in enumerate(frames):
                    loud = sound[start + i * step:start + (i + 1) * step]
                    open_by = int(min(1.0, 4 * float(np.abs(loud).mean())) * 60) if len(loud) else 0
                    frame[380 - open_by // 2:380 + open_by // 2, 200:312] = 0
                yield frames

    def redraw(self, film, sound, count, report, stopped):
        with self._lock, closing(film.frames()) as source:
            self._load(VIDEO, report)
            report("Making the video")
            step = RATE // FPS
            for start in range(0, count, FPS):
                if stopped():
                    raise Stopped
                numbers = [film.number(n) for n in range(start, min(count, start + FPS))]
                shown, made = list(islice(source, len(numbers))), []
                for i, (n, frame) in enumerate(zip(numbers, shown), start):
                    if not film.speaks(n):
                        made.append(None)
                        continue
                    left, top, right, bottom = film.box(n)
                    face = np.array(Image.fromarray(frame[top:bottom, left:right]).resize((256, 256)))
                    loud = sound[i * step:(i + 1) * step]
                    open_by = int(min(1.0, 4 * float(np.abs(loud).mean())) * 30) if len(loud) else 0
                    face[190 - open_by:190 + open_by, 90:166] = 0
                    made.append(face)
                yield numbers, shown, made
