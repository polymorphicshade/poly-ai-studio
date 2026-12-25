"""Live previews: what the video looks like so far, as a small animated PNG."""

from __future__ import annotations

import io
import logging
import random

import numpy as np
from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

LONG_SIDE = 384


def animated(frames: list[Image.Image], fps: float) -> bytes:
    buffer = io.BytesIO()
    frames[0].save(buffer, "PNG", save_all=len(frames) > 1, append_images=frames[1:], duration=max(20, int(1000 / max(1, fps))), loop=0)
    return buffer.getvalue()


def _colours(size: int = 256) -> Image.Image:
    """Something of every colour, to learn from what the VAE makes of them."""
    rng = random.Random(1234)
    grad = Image.linear_gradient("L").resize((size, size))
    img = Image.merge("RGB", (grad, grad.rotate(90), grad.rotate(180)))
    draw = ImageDraw.Draw(img)
    for i in range(80):
        x, y = rng.randrange(size), rng.randrange(size)
        shape = [x, y, x + rng.randrange(8, size // 3), y + rng.randrange(8, size // 3)]
        (draw.ellipse if i % 2 else draw.rectangle)(shape, fill=tuple(rng.randrange(256) for _ in range(3)))
    return img


class Previewer:
    """Turns latents into rough pictures with one matrix instead of the VAE, which would take seconds every time.

    The matrix comes from encoding one picture of known colours, once per loaded model.
    """

    def __init__(self, pipe):
        self.matrix = pipe.__dict__.get("_studio_preview")
        if self.matrix is None:
            self.matrix = pipe._studio_preview = self._learn(pipe)

    @staticmethod
    def _learn(pipe) -> np.ndarray:
        import torch

        from .sampler import _stats

        image = _colours()
        pixels = torch.from_numpy(np.asarray(image, np.float32) / 127.5 - 1).permute(2, 0, 1)[None, :, None]
        with torch.no_grad():
            z = pipe.vae.encode(pixels.to(pipe._execution_device, pipe.vae.dtype)).latent_dist.mode().float().cpu()
        mean, std = _stats(pipe.vae)
        z = ((z - mean) / std)[0, :, 0].numpy()
        count, h, w = z.shape
        target = np.asarray(image.resize((w, h), Image.Resampling.BOX), np.float32) / 127.5 - 1
        known = np.concatenate([z.reshape(count, -1).T, np.ones((h * w, 1), np.float32)], 1)
        return np.linalg.lstsq(known, target.reshape(-1, 3), rcond=None)[0]

    def __call__(self, latents, fps: float) -> bytes:
        """``fps`` is that of the video, which has four frames for every one here."""
        z = latents[0].float().cpu().numpy()
        count, t, h, w = z.shape
        rgb = np.concatenate([z.reshape(count, -1).T, np.ones((t * h * w, 1), np.float32)], 1) @ self.matrix
        rgb = ((np.clip(np.nan_to_num(rgb), -1, 1) + 1) * 127.5).astype(np.uint8).reshape(t, h, w, 3)
        k = LONG_SIDE / max(h, w)
        return animated([Image.fromarray(f).resize((round(w * k), round(h * k)), Image.Resampling.BICUBIC) for f in rgb], fps / 4)
