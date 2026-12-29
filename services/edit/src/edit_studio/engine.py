"""Changes a part of a video with words: reads it, lets the model work on it, and writes the new one.

On a GPU with 24 GB, only one part of the model fits at a time, and a computer with 16 GB of RAM has no room for the others. So each
part is loaded from the disk when its turn comes, and then dropped: the text encoder, one half of the model, the other half.
"""

from __future__ import annotations

import ctypes
import gc
import io
import logging
import math
import random
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from . import media, prompts
from .ffmpeg import Stopped
from .jobs import Hooks
from .weights import QUALITIES, TEXT, TOKENIZER, VAE, VARIANTS, Quality, fetch, weights_of

log = logging.getLogger("uvicorn.error")
MOST_FRAMES = 81          # what the model was trained with; more takes more memory than there is
TRIAL_SECONDS = 2.0
PREVIEW_SIDE = 384
FULL = "The GPU is out of memory. Choose the size 640 or a shorter part, take fewer pictures to go by, or close other programs that use the GPU"


@dataclass(frozen=True)
class Work:
    """What the engine is asked for."""
    video: Path
    start: float
    seconds: float
    width: int                # of the video
    height: int
    matrix: str               # see ffmpeg.probe()
    prompt: str
    pictures: tuple[Path, ...]
    quality: Quality
    steps: int
    size: int
    fps: int
    seed: int
    strength: float
    reference_strength: float
    refine: bool
    sound: bool               # whether the video has any


def most_seconds(fps: int) -> float:
    return MOST_FRAMES / fps


def frame_count(seconds: float, fps: int) -> int:
    """The model takes 5, 9, 13, ... frames: at least as many as the part has."""
    return min(MOST_FRAMES, max(5, 4 * math.ceil((math.ceil(seconds * fps - 1e-6) - 1) / 4) + 1))


def fitted(width: int, height: int, longest: int, least: int = 0) -> tuple[int, int]:
    """The size to work in: about the same shape, with sides that can be divided by 16. Videos are never made much larger than they are."""
    long = max(width, height)
    scale = min(longest, max(least, long)) / long
    return max(16, round(width * scale / 16) * 16), max(16, round(height * scale / 16) * 16)


def tidy() -> None:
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


def animated(pictures: list[Image.Image], fps: float) -> bytes:
    out = io.BytesIO()
    pictures[0].save(out, "PNG", save_all=len(pictures) > 1, append_images=pictures[1:], duration=max(20, int(1000 / fps)), loop=0)
    return out.getvalue()


@dataclass
class Engine:
    """Does one thing at a time. Its methods block: call them in a thread."""
    variant: str = "q4_k_m"
    loaded: list[str] = field(default_factory=list)   # for people
    _vae: Any = None
    _colours: np.ndarray | None = None
    _words: dict[str, Any] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def __post_init__(self):
        if self.variant not in VARIANTS:
            raise ValueError(f"EDIT_VARIANT has to be one of {', '.join(VARIANTS)}, and not {self.variant}")

    def unload(self) -> list[str]:
        """Waits for running work."""
        with self._lock:
            was, self.loaded, self._vae = self.loaded, [], None
            tidy()
            return was

    def change(self, work: Work, target: Path, hooks: Hooks) -> None:
        import torch

        with self._lock:
            failed: Exception | None = None
            try:
                self._change(work, target, hooks)
            except torch.OutOfMemoryError:
                failed = RuntimeError(FULL)
            except Exception as e:
                if not isinstance(e, Stopped):
                    log.exception("The model failed")
                failed = e.with_traceback(None)  # it would hold on to everything on the GPU
            # Nothing large stays: the next change begins with another part of the model anyway.
            self.loaded, self._vae = [], None
            tidy()
            if failed:
                raise failed

    def _change(self, work: Work, target: Path, hooks: Hooks) -> None:
        import torch

        from . import network, sampler

        if not torch.cuda.is_available():
            raise RuntimeError("Changing videos needs an NVIDIA GPU, and this service sees none")
        quality, count = work.quality, frame_count(work.seconds, work.fps)
        size = fitted(work.width, work.height, work.size, 640)
        hooks.status("Reading the video")
        source = media.frames(work.video, work.start, work.fps, count, size, work.matrix)
        pictures = []
        for file in work.pictures:
            with Image.open(file) as image:
                pictures.append(np.asarray(image.convert("RGB").resize(fitted(*image.size, work.size), Image.Resampling.LANCZOS))[None])
        # All that it needs first, so that a missing connection shows before minutes of work.
        half_files = [(fetch(weights_of(half, self.variant), hooks.status), [fetch(f, hooks.status) for f in ([half.fast] if quality.fast else [half.refine] if work.refine else []) if f])
                      for half in quality.halves]
        folders = {file: fetch(file, hooks.status) for file in (TEXT, TOKENIZER, VAE)}
        hooks.check()

        words, no_words = self._read_words([prompts.for_model(work.prompt, len(pictures)), prompts.NEGATIVE], folders, hooks)
        hooks.check()
        hooks.status("Looking at the video")
        self._load_vae(folders[VAE])
        video = self._encode(source)
        shown = [self._encode(p) for p in pictures]
        self._learn_colours()
        del source, pictures

        def load(half: int) -> Any:
            self.loaded = []
            tidy()
            hooks.check()
            part = f", part {half + 1} of {len(half_files)}" if len(half_files) > 1 else ""
            hooks.status(f"Loading the model{part}")
            weights, additions = half_files[half]
            model = network.load(weights, quality.net)
            for file in additions:
                network.add(model, file)
            self.loaded = [f"Bernini-R ({quality.label})"]
            hooks.status("Changing the video")
            return model

        def on_step(step: int, estimate: Any) -> None:
            hooks.progress(step, work.steps)
            if step < work.steps:
                hooks.preview(self._sketch(estimate, work.fps))

        hooks.progress(0, work.steps)
        made = sampler.sample(load, len(half_files), video, shown, words.cuda(), no_words.cuda(), work.steps, quality.fast,
                              sampler.Guidance(work.strength, work.reference_strength), work.seed, on_step, hooks.check)
        self.loaded = []
        del video, shown
        tidy()
        hooks.status("Making the pictures")
        result = self._decode(made)
        hooks.check()
        hooks.status("Saving the video")
        keep = max(1, math.ceil(work.seconds * work.fps - 1e-6))
        media.write(target, result[:keep], work.fps, (work.video, work.start, keep / work.fps) if work.sound else None)

    # ------------------------------------------------------------------ words

    def _read_words(self, texts: list[str], folders: dict, hooks: Hooks) -> list[Any]:
        """What the texts mean to the model. The last ones are remembered, since a change is rarely right the first time."""
        import torch

        if missing := [t for t in texts if t not in self._words]:
            from transformers import AutoTokenizer, BitsAndBytesConfig, UMT5EncoderModel

            hooks.status("Reading the words")
            tokenizer = AutoTokenizer.from_pretrained(folders[TOKENIZER])
            # In 4 bits, since it would take 11 GB otherwise.
            small = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.bfloat16)
            encoder = UMT5EncoderModel.from_pretrained(folders[TEXT], quantization_config=small, dtype=torch.bfloat16, device_map={"": 0})
            with torch.no_grad():
                for text in missing:
                    ids = tokenizer(text, max_length=512, padding="max_length", truncation=True, return_attention_mask=True, return_tensors="pt").to("cuda")
                    found = encoder(ids.input_ids, ids.attention_mask).last_hidden_state
                    # The model expects nothing where there are no words.
                    self._words[text] = (found * ids.attention_mask[..., None]).to(torch.bfloat16).cpu()
            del encoder, found, ids
            tidy()
        for text in texts:
            self._words[text] = self._words.pop(text)  # to the end: the first ones are forgotten
        while len(self._words) > 32:
            del self._words[next(iter(self._words))]
        return [self._words[t] for t in texts]

    # ------------------------------------------------------------------ pictures

    def _load_vae(self, folder: Path) -> None:
        """What turns pictures into the model's own small ones, and back."""
        import torch
        from diffusers import AutoencoderKLWan

        self._vae = AutoencoderKLWan.from_pretrained(folder, torch_dtype=torch.float32).to("cuda").eval()

    def _scale(self) -> tuple[Any, Any]:
        import torch

        return tuple(torch.tensor(v, device="cuda", dtype=torch.float32).view(1, -1, 1, 1, 1) for v in (self._vae.config.latents_mean, self._vae.config.latents_std))

    def _encode(self, pictures: np.ndarray) -> Any:
        import torch

        x = torch.from_numpy(np.array(pictures)).cuda().permute(3, 0, 1, 2)[None].float() / 127.5 - 1
        mean, std = self._scale()
        with torch.no_grad():
            return (self._vae.encode(x).latent_dist.mode() - mean) / std

    def _decode(self, latent: Any) -> np.ndarray:
        import torch

        mean, std = self._scale()
        with torch.no_grad():
            try:
                x = self._vae.decode(latent * std + mean, return_dict=False)[0]
            except torch.OutOfMemoryError:
                x = None
            if x is None:  # not in the handler above, which would keep what has filled the memory
                tidy()
                log.warning("There is little memory left on the GPU, so the pictures are made in tiles")
                self._vae.enable_tiling()
                x = self._vae.decode(latent * std + mean, return_dict=False)[0]
            return ((x[0].clamp(-1, 1) + 1) * 127.5).round().to(torch.uint8).permute(1, 2, 3, 0).cpu().numpy()

    def _learn_colours(self) -> None:
        """What the model's numbers look like, roughly: from what becomes of a picture with all kinds of colours. For the previews."""
        if self._colours is not None:
            return
        size, rng = 256, random.Random(1234)
        grey = Image.linear_gradient("L").resize((size, size))
        image = Image.merge("RGB", (grey, grey.rotate(90), grey.rotate(180)))
        pen = ImageDraw.Draw(image)
        for i in range(80):
            x, y = rng.randrange(size), rng.randrange(size)
            box = [x, y, x + rng.randrange(8, size // 3), y + rng.randrange(8, size // 3)]
            (pen.ellipse if i % 2 else pen.rectangle)(box, fill=tuple(rng.randrange(256) for _ in range(3)))
        numbers = self._encode(np.asarray(image)[None])[0, :, 0].cpu().numpy()
        count, h, w = numbers.shape
        seen = np.asarray(image.resize((w, h), Image.Resampling.BOX), np.float32) / 127.5 - 1
        known = np.concatenate([numbers.reshape(count, -1).T, np.ones((h * w, 1), np.float32)], 1)
        self._colours = np.linalg.lstsq(known, seen.reshape(-1, 3), rcond=None)[0]

    def _sketch(self, latent: Any, fps: float) -> bytes:
        numbers = latent[0].float().cpu().numpy()
        count, t, h, w = numbers.shape
        seen = np.concatenate([numbers.reshape(count, -1).T, np.ones((t * h * w, 1), np.float32)], 1) @ self._colours
        seen = ((np.clip(np.nan_to_num(seen), -1, 1) + 1) * 127.5).astype(np.uint8).reshape(t, h, w, 3)
        k = PREVIEW_SIDE / max(h, w)
        return animated([Image.fromarray(p).resize((round(w * k), round(h * k)), Image.Resampling.BICUBIC) for p in seen], fps / 4)


class MockEngine:
    """No model: turns the colours around and writes MOCK on it."""

    def __init__(self, delay: float = 0.3):
        self.delay, self.loaded = delay, []
        self.asked: list[Work] = []

    def unload(self) -> list[str]:
        was, self.loaded = self.loaded, []
        return was

    def change(self, work: Work, target: Path, hooks: Hooks) -> None:
        self.asked.append(work)
        hooks.status("Changing the video")
        self.loaded = ["Mock"]
        count = frame_count(work.seconds, work.fps)
        source = 255 - media.frames(work.video, work.start, work.fps, count, fitted(work.width, work.height, work.size, 640), work.matrix)
        for step in range(work.steps):
            hooks.check()
            time.sleep(self.delay)
            hooks.progress(step + 1, work.steps)
            hooks.preview(animated([Image.fromarray(p).resize((192, 108)) for p in source[::4]], work.fps / 4))

        def marked(picture: np.ndarray) -> np.ndarray:
            image = Image.fromarray(picture)
            ImageDraw.Draw(image).text((8, 8), "MOCK", fill="white")
            return np.asarray(image)

        keep = max(1, math.ceil(work.seconds * work.fps - 1e-6))
        media.write(target, map(marked, source[:keep]), work.fps, (work.video, work.start, keep / work.fps) if work.sound else None)


__all__ = ["FULL", "QUALITIES", "TRIAL_SECONDS", "Engine", "MockEngine", "Work", "most_seconds"]
