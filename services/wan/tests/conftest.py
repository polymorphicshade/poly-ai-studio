import os

os.environ["CUDA_VISIBLE_DEVICES"] = "-1"  # nothing here may use a GPU
os.environ["HF_HUB_OFFLINE"] = "1"  # or download anything
os.environ["WAN_ENABLE_MOCK"] = "1"
os.environ["API_BASE_URL"] = "/api"

import io

import pytest
from PIL import Image, ImageDraw

from wan_animate.video import VideoWriter


def walker(i: int, size=(160, 288)) -> Image.Image:
    """Something bright that moves to the right; the mock detector finds a person there."""
    img = Image.new("RGB", size, (20, 30, 40))
    x = size[0] * (0.3 + 0.004 * i)
    ImageDraw.Draw(img).ellipse([x - 20, size[1] / 2 - 20, x + 20, size[1] / 2 + 20], fill=(255, 240, 220))
    return img


@pytest.fixture(scope="session")
def clip(tmp_path_factory):
    """Two seconds at 30 fps, without sound."""
    path = tmp_path_factory.mktemp("clip") / "walk.mp4"
    with VideoWriter(path, 30) as writer:
        for i in range(60):
            writer.write(walker(i))
    return path


@pytest.fixture(scope="session")
def loud_clip(clip):
    """The same with a tone that is over before the picture is."""
    from wan_animate.video import _run

    path = clip.with_name("loud.mp4")
    _run(["-i", str(clip), "-f", "lavfi", "-t", "1.5", "-i", "sine=440", "-c:v", "copy", "-c:a", "aac", str(path)], "no")
    return path


@pytest.fixture
def character():
    img = Image.new("RGB", (300, 400), (90, 90, 160))
    ImageDraw.Draw(img).ellipse([100, 150, 200, 250], fill=(255, 220, 190))
    return img


def png(img) -> bytes:
    buffer = io.BytesIO()
    img.save(buffer, "PNG")
    return buffer.getvalue()
