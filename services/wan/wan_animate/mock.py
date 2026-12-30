"""Stand-ins for the models, for tests and for looking at the web UI without a GPU: WAN_ENABLE_MOCK=1, model "mock"."""

from __future__ import annotations

import math
import os
import time

import numpy as np
from PIL import Image, ImageDraw, ImageOps

BODY = [
    [0.50, 0.14], [0.50, 0.24], [0.42, 0.24], [0.39, 0.38], [0.37, 0.51], [0.58, 0.24], [0.61, 0.38], [0.63, 0.51], [0.45, 0.52],
    [0.45, 0.71], [0.45, 0.90], [0.55, 0.52], [0.55, 0.71], [0.55, 0.90], [0.48, 0.12], [0.52, 0.12], [0.46, 0.13], [0.54, 0.13],
]


def detect(image: Image.Image) -> dict:
    """A figure where the picture is brightest, so that it follows what moves. Nobody in a picture of one colour."""
    grey = np.asarray(ImageOps.grayscale(image).resize((64, 64)), np.float32)
    if np.ptp(grey) < 8:
        return {"width": image.width, "height": image.height, "people": []}
    light = np.clip(grey - grey.mean(), 0, None)
    ys, xs = np.mgrid[0:64, 0:64]
    dx, dy = float((xs * light).sum() / light.sum() / 63) - 0.5, (float((ys * light).sum() / light.sum() / 63) - 0.5) * 0.3
    body = [[round(x + dx, 5), round(y + dy, 5)] for x, y in BODY]
    x, y = body[0]
    face = [[round(x + 0.03 * math.cos(a), 5), round(y + 0.03 * math.sin(a), 5)] for a in np.linspace(0, 2 * math.pi, 68)]
    feet = [[body[13][0] + 0.02, body[13][1] + 0.02], [body[10][0] - 0.02, body[10][1] + 0.02]]
    return {"width": image.width, "height": image.height, "people": [{"body": body, "face": face, "feet": feet}]}


class MockSampler:
    """Draws the skeleton over the character. Takes the same calls as the real one."""

    calls: list[dict] = []

    def __init__(self, pipe, character, prompt, negative_prompt, size, steps, guidance, seed, replace, carried):
        self.character, self.steps, self.size = character, steps, size
        MockSampler.calls.append({"prompt": prompt, "size": size, "steps": steps, "guidance": guidance, "seed": seed, "replace": replace, "carried": carried, "segments": []})
        self.delay = float(os.environ.get("WAN_MOCK_DELAY") or 0)

    def segment(self, seg, poses, faces, background=None, masks=None, on_step=lambda step, estimate: None):
        assert len(poses) == len(faces) == seg.length and all(p.size == self.size for p in poses)
        MockSampler.calls[-1]["segments"].append(seg)
        for step in range(self.steps):
            time.sleep(self.delay)
            on_step(step + 1, lambda: poses[seg.carried :: 4])
        frames = []
        for i in range(seg.carried, seg.length):
            picture = self.character.resize(self.size)
            if background:
                picture = Image.composite(picture, background[i], masks[i])
            picture = Image.blend(picture, poses[i], 0.5)
            ImageDraw.Draw(picture).text((8, 8), "MOCK", fill=(255, 255, 255))
            frames.append(np.asarray(picture))
        return np.stack(frames)


class MockClips:
    """Image to video: the picture moves to the right, and back when it has to end somewhere."""

    calls: list[dict] = []

    def __init__(self, variant, report):
        self.variant = variant

    def make(self, first, last, prompt, negative, count, steps, guidance, shift, sampler, seed, adapters, report, on_step):
        from .preview import animated

        MockClips.calls.append({"prompt": prompt, "size": first.size, "count": count, "steps": steps, "guidance": guidance, "seed": seed, "last": last is not None, "adapters": [adapters("high"), adapters("low")]})
        delay = float(os.environ.get("WAN_MOCK_DELAY") or 0)
        for step in range(steps):
            time.sleep(delay)
            on_step(step + 1, lambda: animated([first.resize((first.width // 2, first.height // 2))], 4))
        frames = []
        for i in range(count):
            at = i / max(1, count - 1)
            frame = Image.new(first.mode, first.size)
            frame.paste(last if last and i == count - 1 else first, (0 if last and i == count - 1 else round(at * first.width / 8), 0))
            frames.append(np.asarray(frame))
        return np.stack(frames)


class MockPreviewer:
    def __init__(self, pipe):
        pass

    def __call__(self, frames, fps: float) -> bytes:
        from .preview import animated

        return animated([f.resize((f.width // 2, f.height // 2)) for f in frames], fps / 4)
