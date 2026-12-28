"""The model that redraws a mouth to match a sound: MuseTalk 1.5, https://github.com/TMElyralab/MuseTalk (MIT).

It gets a face with its lower half blacked out, the same face as it is, and what is heard around that moment, and draws the
lower half in one step. Every frame is made by itself, so the order doesn't matter, and nothing drifts over time.

Only its weights are used. Its own code finds the faces with packages that are hard to install; film.py does that here."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

SIDE = 256          # of the faces, in pixels
STEPS = 50          # of what Whisper hears, per second
AROUND = 10         # of those for a frame: it begins four before it and ends after the five that follow
BATCH = 8           # frames at once
RATE, FPS = 16000, 25
CHUNK = 30 * RATE   # what Whisper listens to at once


def _positions(count: int, width: int) -> np.ndarray:
    """What tells the model which of the sounds comes when."""
    at = np.arange(count)[:, None] * np.exp(np.arange(0, width, 2) * (-math.log(10000.0) / width))
    out = np.zeros((count, width), np.float32)
    out[:, 0::2], out[:, 1::2] = np.sin(at), np.cos(at)
    return out


class Lips:
    def __init__(self, folder: str, vae: str, ears: str):
        """The folders with MuseTalk, the image encoder of Stable Diffusion, and Whisper."""
        import torch
        from diffusers import AutoencoderKL, UNet2DConditionModel
        from transformers import WhisperFeatureExtractor, WhisperModel

        model = Path(folder) / "musetalkV15"
        self.unet = UNet2DConditionModel.from_config(json.loads((model / "musetalk.json").read_text("utf-8")))
        self.unet.load_state_dict(torch.load(model / "unet.pth", map_location="cpu", weights_only=True))
        self.vae = AutoencoderKL.from_pretrained(vae)
        self.features = WhisperFeatureExtractor.from_pretrained(ears)
        self.ears = WhisperModel.from_pretrained(ears).encoder
        for part in self.parts:
            part.requires_grad_(False).eval().to("cuda", torch.float16)

    @property
    def parts(self) -> list[Any]:
        return [self.unet, self.vae, self.ears]

    def hear(self, sound: np.ndarray, frames: int) -> Any:
        """What the model needs to know of a sound, for every frame."""
        import torch

        with torch.no_grad():
            pieces = []
            for start in range(0, len(sound), CHUNK):
                heard = self.features(sound[start:start + CHUNK], sampling_rate=RATE, return_tensors="pt").input_features
                layers = self.ears(heard.to("cuda", torch.float16), output_hidden_states=True).hidden_states
                pieces.append(torch.stack(layers, dim=2)[0])  # steps, layers, width
            heard = torch.cat(pieces)[:len(sound) * STEPS // RATE]
            before = 4
            after = max(0, 2 * (frames - 1) + AROUND - before - len(heard))
            heard = torch.cat([heard.new_zeros(before, *heard.shape[1:]), heard, heard.new_zeros(after, *heard.shape[1:])])
            around = (torch.arange(frames)[:, None] * (STEPS // FPS) + torch.arange(AROUND)).to(heard.device)
            heard = heard[around].flatten(1, 2)
            return heard + torch.from_numpy(_positions(*heard.shape[1:])).to(heard)

    def learn(self, faces: np.ndarray) -> np.ndarray:
        """Faces as the model takes them. They stay the same whatever is said, so this is only done once.

        ``faces``: count, height, width, red green blue, from 0 to 255."""
        import torch

        with torch.no_grad():
            out = []
            for start in range(0, len(faces), BATCH):
                images = torch.from_numpy(faces[start:start + BATCH]).to("cuda", torch.float16).permute(0, 3, 1, 2) / 127.5 - 1
                hidden = images.clone()
                hidden[:, :, SIDE // 2:] = -1
                known = [self.vae.encode(i).latent_dist.mode() * self.vae.config.scaling_factor for i in (hidden, images)]
                out.append(torch.cat(known, dim=1).cpu().numpy())
            return np.concatenate(out)

    def draw(self, known: np.ndarray, heard: Any) -> np.ndarray:
        """The faces with another mouth, in the shape in which ``learn`` got them."""
        import torch

        with torch.no_grad():
            out = []
            for start in range(0, len(known), BATCH):
                faces = torch.from_numpy(known[start:start + BATCH]).to("cuda", torch.float16)
                made = self.unet(faces, torch.zeros(1, device="cuda", dtype=torch.long), encoder_hidden_states=heard[start:start + BATCH]).sample
                images = self.vae.decode(made / self.vae.config.scaling_factor).sample
                out.append(((images.float() + 1) * 127.5).clamp(0, 255).round().to(torch.uint8).permute(0, 2, 3, 1).cpu().numpy())
            return np.concatenate(out)
