"""The picture of a face: reading it, finding the face in it, cutting out the square that speaks, and putting it back."""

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
Box = tuple[float, float, float, float]  # left, top, width and height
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


class Detector:
    """Finds all faces in a picture."""

    def __init__(self):
        import cv2

        self._net = cv2.FaceDetectorYN.create(detector(), "", (320, 320), 0.6)

    def __call__(self, image: Image.Image) -> list[Box]:
        scale = min(1.0, 640 / max(image.size))  # it was made for faces of up to 300 pixels
        small = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
        self._net.setInputSize(small.size)
        found = self._net.detect(np.asarray(small)[:, :, ::-1].copy())[1]
        return [] if found is None else [tuple(v / scale for v in face[:4]) for face in found.tolist()]


def find_face(image: Image.Image) -> Box | None:
    """The largest one. None if there is none, or nothing to look for it with."""
    try:
        return max(Detector()(image), key=lambda f: f[2] * f[3], default=None)
    except Exception as e:  # only the square has to be moved by hand then
        log.warning("The face in a picture can't be looked for: %s", e)
        return None


def square_for(size: tuple[int, int], face: Box | None) -> Square:
    """Around the face, or else what is most likely to have it in a portrait: the middle, from the top."""
    width, height = size
    if face is None:
        side = min(size)
        return Square(x=(width - side) // 2, y=0, size=side)
    x, y, w, h = face
    side = max(SMALLEST, min(width, height, round(ROOM * max(w, h))))
    # A little more below the face than above it.
    return Square(x=max(0, round(x + w / 2 - side / 2)), y=max(0, round(y + h / 2 - 0.48 * side)), size=side).inside(width, height)


def cut(picture: Path, square: Square, target: Path | io.BytesIO, side: int = SIDE) -> None:
    """The square, as a model gets it."""
    with Image.open(picture) as image:
        part = image.convert("RGB").crop((square.x, square.y, square.x + square.size, square.y + square.size))
    part.resize((side, side), Image.Resampling.LANCZOS).save(target, "PNG")


def even(size: tuple[int, int]) -> tuple[int, int]:
    """Videos have an even number of pixels on each side."""
    return size[0] // 2 * 2, size[1] // 2 * 2


class Place:
    """The whole picture, with room for the square that speaks."""

    def __init__(self, picture: Path, square: Square, soft: float = 0.12):
        """``soft``: how much of the square, on each side, goes over into the picture."""
        with Image.open(picture) as image:
            self._picture = image.convert("RGB").crop((0, 0, *even(image.size)))
            width, height = image.size
        self.size, self._square = self._picture.size, square

        def fade(before: bool, after: bool) -> np.ndarray:
            """From 0 to 1 and back, but only on the sides where the picture goes on."""
            at = (np.arange(square.size) + 0.5) / square.size / soft
            line = np.ones(square.size)
            for there, side in ((before, at), (after, at[::-1])):
                if there:
                    line = np.minimum(line, side)
            return line * line * (3 - 2 * line)

        across = fade(square.x > 0, square.x + square.size < width)
        down = fade(square.y > 0, square.y + square.size < height)
        self._mask = Image.fromarray((np.outer(down, across) * 255).round().astype(np.uint8))

    def put(self, made: np.ndarray) -> np.ndarray:
        """``made``: what the model made of the square."""
        out = self._picture.copy()
        out.paste(Image.fromarray(made).resize(self._mask.size, Image.Resampling.LANCZOS), (self._square.x, self._square.y), self._mask)
        return np.asarray(out)


def tune(picture: Path, square: Square, made: bytes, target: Path) -> None:
    """The picture with another square in it, which shows the same person in another way. It keeps its size."""
    with Image.open(io.BytesIO(made)) as image:
        new = Place(picture, square, soft=0.05).put(np.asarray(image.convert("RGB")))
    with Image.open(picture) as image:
        out = image.convert("RGB")
    out.paste(Image.fromarray(new), (0, 0))  # which can be a pixel smaller
    out.save(target, "PNG")
