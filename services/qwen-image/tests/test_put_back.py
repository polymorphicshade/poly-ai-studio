"""Putting an edited selection back into the original: the blend, and lining up what the model moved."""

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFilter

from qwen_image import selection as sel
from qwen_image.align import align
from qwen_image.engine import Engine, Options

SIZE = (900, 600)
BOX = [350, 200, 550, 400]


def photo(size=SIZE):
    """Something with details at every scale, like a photo."""
    rng, out = np.random.default_rng(3), np.zeros((size[1], size[0], 3))
    for cells in (6, 20, 70, 200):
        small = Image.fromarray(rng.integers(0, 256, (cells, cells, 3), dtype=np.uint8))
        out += np.asarray(small.resize(size, Image.Resampling.BICUBIC), dtype=float) / 4
    return Image.fromarray(out.astype(np.uint8))


def redraw(image, dx=0.0, dy=0.0, zoom=1.0):
    """What the model does: the picture moved, a bit softer and brighter, and the selection in red."""
    pad = 50  # so that no black strip comes in at the border, as the model wouldn't draw one
    out = Image.fromarray(np.pad(np.asarray(image), ((pad, pad), (pad, pad), (0, 0)), mode="reflect"))
    out = out.transform(image.size, Image.Transform.AFFINE, (1 / zoom, 0, pad - dx / zoom, 0, 1 / zoom, pad - dy / zoom), Image.Resampling.BICUBIC)
    out = out.filter(ImageFilter.GaussianBlur(0.7)).point(lambda v: min(255, int(v * 1.05 + 4)))
    ImageDraw.Draw(out).rectangle([round(v * zoom + d) for v, d in zip(BOX, (dx, dy, dx, dy))], fill=(255, 0, 0))
    return out


def difference(a, b, box):
    a, b = (np.asarray(i.crop(box), dtype=float) for i in (a, b))
    return np.abs(a - b).mean()


@pytest.mark.parametrize("width", [4, 12, 200])
@pytest.mark.parametrize("feather", [0, 3, 8, 40])
def test_nothing_of_the_original_shines_through_the_selection(width, feather):
    mask = sel.mask_from_boxes([[300, 100, 300 + width - 1, 300]], (800, 400))
    black, white = (Image.new("RGB", mask.size, c) for c in ("black", "white"))
    row = np.asarray(sel.composite_inside(black, white, mask, feather))[200, :, 0]
    assert (row[300:300 + width] == 255).all()
    assert (np.diff(row[:300].astype(int)) >= 0).all()  # it only fades outside
    assert row[300 - 2 * feather - 3] <= 6
    if feather > 3:
        assert 100 < row[300 - feather] < 160
    if not feather:
        assert row[299] == 0


@pytest.mark.parametrize("move, size", [
    ({"dx": 3.4, "dy": -2.2}, SIZE), ({"zoom": 1.012}, SIZE), ({"dx": -8, "dy": 5, "zoom": 0.994}, SIZE),
    ({"dx": -8, "dy": 5, "zoom": 0.994}, (2400, 1600)),
])
def test_a_moved_redraw_is_lined_up(move, size):
    image, mask = photo(size), sel.mask_from_boxes([BOX], size)
    moved, still = redraw(image, **move), redraw(image)
    fixed, shift = align(image, moved, mask)
    around = (560, 150, 760, 450)
    assert shift > 2 and fixed.size == size
    assert difference(fixed, still, around) < 0.25 * difference(moved, still, around)


def test_what_fits_is_left_alone():
    image, mask = photo(), sel.mask_from_boxes([BOX], SIZE)
    for edited in (redraw(image), image, image.convert("RGBA")):
        assert align(image, edited, mask) == (edited, 0.0)


def test_no_guessing():
    """With nothing to go by, or another picture altogether, the edit stays where the model put it."""
    image, mask = photo(), sel.mask_from_boxes([BOX], SIZE)
    plain = Image.new("RGB", SIZE, (90, 90, 90))
    other = image.transpose(Image.Transpose.ROTATE_180)
    assert align(plain, redraw(plain, 5), mask)[1] == 0
    assert align(image, other, mask) == (other, 0.0)
    assert align(image, redraw(image, 40), mask)[1] == 0
    everything = Image.new("L", SIZE, 255)
    assert align(image, redraw(image, 5), everything)[1] == 0


def test_edits_are_lined_up(monkeypatch):
    monkeypatch.setenv("QWEN_IMAGE_ENABLE_MOCK", "1")
    engine = Engine("mock")
    image, mask = photo(), sel.mask_from_boxes([BOX], SIZE)
    monkeypatch.setattr(engine, "_run", lambda *a, **k: ([redraw(image, 6, 4).convert("RGBA"), redraw(image)], 1))
    for r in (engine.edit(image, "make it red", mask, opts=Options()), engine.face(image, image, mask, opts=Options()),
              engine.controlnet("a red box", inpaint_image=image, mask=mask, opts=Options())):
        assert r.info["moved_px"] == [pytest.approx(7.2, abs=0.5), 0.0]
        for out in r.images:
            assert out.mode == "RGB" and out.crop((0, 0, 300, 600)).tobytes() == image.crop((0, 0, 300, 600)).tobytes()
            assert difference(out, Image.new("RGB", SIZE, (255, 0, 0)), (352, 202, 548, 398)) < 1
    untouched = engine.edit(image, "make it red", mask, keep_outside=False)
    assert untouched.info["moved_px"] == []
