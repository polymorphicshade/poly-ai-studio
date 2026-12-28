"""The picture of a face: reading it, finding the face in it, and cutting out the square that speaks."""

from __future__ import annotations

import io
import logging
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

from .engine import SIDE

log = logging.getLogger("uvicorn.error")

LARGEST, SMALLEST = 2048, 64
DETECTOR = "opencv/face_detection_yunet", "face_detection_yunet_2023mar.onnx", "3cc26e7f1014a5ee5d74a42acee58bafc9d0a310"  # MIT, 230 KB
ROOM = 2.0  # how much larger than the face the square is: the hair and the shoulders, as in the videos the model was trained with


class Square(BaseModel):
    """A part of the picture, in its pixels."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    size: int = Field(ge=SMALLEST)

    def inside(self, width: int, height: int) -> Square:
        """Moved and made smaller until it is in the picture."""
        size = min(self.size, width, height)
        return Square(x=min(self.x, width - size), y=min(self.y, height - size), size=size)


def read(data: bytes) -> Image.Image:
    """Upright and without transparency. Raises a ValueError with a reason for people."""
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((LARGEST, LARGEST))
        if "A" in image.getbands() or "transparency" in image.info:
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "#d9d9d9"), image)
        image = image.convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise ValueError("That file is not a picture that can be read") from e
    if min(image.size) < SMALLEST:
        raise ValueError(f"The picture is too small. It needs at least {SMALLEST} pixels on each side, and better {SIDE}")
    return image


def detector() -> str:
    """The file of the model that finds faces. It downloads the first time."""
    from huggingface_hub import hf_hub_download

    repo, file, revision = DETECTOR
    return hf_hub_download(repo, file, revision=revision)


def find_face(image: Image.Image) -> tuple[float, float, float, float] | None:
    """The largest one: left, top, width and height. None if there is none, or nothing to look for it with."""
    try:
        import cv2

        scale = min(1.0, 640 / max(image.size))  # it was made for faces of up to 300 pixels
        small = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
        found = cv2.FaceDetectorYN.create(detector(), "", small.size, 0.6).detect(np.asarray(small)[:, :, ::-1].copy())[1]
    except Exception as e:  # only the square has to be moved by hand then
        log.warning("The face in a picture can't be looked for: %s", e)
        return None
    if found is None or not len(found):
        return None
    x, y, w, h = max(found.tolist(), key=lambda f: f[2] * f[3])[:4]
    return x / scale, y / scale, w / scale, h / scale


def square_for(size: tuple[int, int], face: tuple[float, float, float, float] | None) -> Square:
    """Around the face, or else what is most likely to have it in a portrait: the middle, from the top."""
    width, height = size
    if face is None:
        side = min(size)
        return Square(x=(width - side) // 2, y=0, size=side)
    x, y, w, h = face
    side = max(SMALLEST, min(width, height, round(ROOM * max(w, h))))
    # A little more below the face than above it.
    return Square(x=max(0, round(x + w / 2 - side / 2)), y=max(0, round(y + h / 2 - 0.48 * side)), size=side).inside(width, height)


def cut(picture: Path, square: Square, target: Path) -> None:
    """What the model gets."""
    with Image.open(picture) as image:
        part = image.convert("RGB").crop((square.x, square.y, square.x + square.size, square.y + square.size))
    part.resize((SIDE, SIDE), Image.Resampling.LANCZOS).save(target, "PNG")
