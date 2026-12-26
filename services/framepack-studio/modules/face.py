"""A picture of a face that the people in a video should have, given to the FramePack model itself.

There is no model for faces in here. The transformer already takes two kinds of pictures, and the face goes in as one more of them:

- What its image encoder saw. These are tokens next to the words of the prompt, normally of the start image alone. The face's tokens are
  put behind them, so in every section the model can look up who the person is, however far it has got from the start image.
- Finished frames to go on from, each with its place in time. With ``hold`` the face is also one of those, far away from the section
  that is made. This is stronger, but parts of the picture other than the face can get into the video too.
"""

from __future__ import annotations

import numpy as np
import torch
from PIL import Image, ImageFilter

STRENGTH = 0.6
FAR = 9  # latent frames between the face and the frames nearest to it: a section's length


def _fit(image: np.ndarray, width: int, height: int, behind: Image.Image) -> np.ndarray:
    """All of the picture, as big as it can be on top of another one."""
    picture = Image.fromarray(image)
    scale = min(width / picture.width, height / picture.height)
    size = max(1, round(picture.width * scale)), max(1, round(picture.height * scale))
    behind.paste(picture.resize(size, Image.LANCZOS), ((width - size[0]) // 2, (height - size[1]) // 2))
    return np.array(behind)


def square(image: np.ndarray) -> np.ndarray:
    """The picture on a square, as the image encoder squeezes everything into one and faces shouldn't get wider."""
    side = max(image.shape[:2])
    return _fit(image, side, side, Image.new("RGB", (side, side), tuple(int(v) for v in image.reshape(-1, 3).mean(0))))


def frame(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """The picture as a frame of the video: all of it, with a blurred copy around it."""
    picture = Image.fromarray(image)
    scale = max(width / picture.width, height / picture.height)
    size = max(width, round(picture.width * scale)), max(height, round(picture.height * scale))
    left, top = (size[0] - width) // 2, (size[1] - height) // 2
    behind = picture.resize(size, Image.BILINEAR).crop((left, top, left + width, top + height)).filter(ImageFilter.GaussianBlur(max(width, height) / 20))
    return _fit(image, width, height, behind)


def add_tokens(seen: torch.Tensor, face: torch.Tensor, strength: float) -> torch.Tensor:
    """What the image encoder saw, followed by what it saw of the face. Less strength: more like what is there already."""
    if strength <= 0:
        return seen
    return torch.cat([seen, torch.lerp(seen, face.to(seen), float(min(strength, 1)))], dim=1)


def add_frame(clean_latents: torch.Tensor, indices: torch.Tensor, others: list, face: torch.Tensor, backwards: bool):
    """The face as one more finished frame: (clean_latents, their indices). ``others``: the indices of everything else.

    It goes on the side where the finished frames are: after the section for a model that works ``backwards``, and before it otherwise.
    """
    known = torch.cat([indices, *(i for i in others if i is not None)], dim=1)
    place = known.max() + FAR if backwards else known.min() - FAR
    return torch.cat([clean_latents, face.to(clean_latents)], dim=2), torch.cat([indices, place.reshape(1, 1).to(indices)], dim=1)
