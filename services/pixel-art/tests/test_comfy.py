"""How ComfyUI is started, and how Wan's frames become a sheet. ComfyUI itself isn't needed."""

import io
import zipfile

import httpx
from conftest import picture, png
from PIL import Image

from pixel_art.alpha import _scale, _size, make_sheet
from pixel_art.comfy import Comfy, problem
from pixel_art.config import Settings


def test_memory_is_for_small_computers(tmp_path):
    comfy = Comfy(Settings())
    small, large = {"1": {"class_type": "UNETLoader"}}, {"1": {"class_type": "UnetLoaderGGUF"}}
    assert (comfy._mode(small), comfy._mode(large)) == ("usual", "large")
    comfy._home = type("Home", (), {"name": str(tmp_path)})()
    assert "--cache-none" in comfy._command("large") and "--cache-ram" in comfy._command("usual") and "--listen" in comfy._command("usual")
    comfy.config.keep_in_ram = True
    assert comfy._mode(large) == "" and "--disable-pinned-memory" not in comfy._command("")


def test_what_comfyui_does_not_like():
    answer = httpx.Response(400, json={"error": {"message": "Prompt outputs failed validation"}, "node_errors": {"3": {"class_type": "KSampler", "errors": [{"message": "Value too big", "details": "steps"}]}}})
    assert problem(answer, {"3": {"_meta": {"title": "Sampler"}}}) == "Prompt outputs failed validation\nSampler: Value too big (steps)"


def test_frames_keep_their_pixels():
    sprite = picture()  # 16 pixels wide without the empty space
    size = _size(sprite)
    k, x, y = _scale(sprite, size, 0.15)
    assert size == (640, 640) and (k, x, y) == (28, 96, 96)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as files:
        for i in range(3):
            frame = Image.new("RGBA", size)
            frame.paste((255, 0, 0, 255), (x + i * k + 3, y, x + 448 + i * k, y + 448))  # it moves, and isn't quite in line
            files.writestr(f"{i}.png", png(frame))
    sheet, rows, columns, width, height = make_sheet(out.getvalue(), k, x, y)
    assert (rows, columns, width, height) == (2, 2, 18, 16) and sheet.size == (2 * 18 * k, 2 * 16 * k)
