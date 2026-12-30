"""Tool 10t: Wan-Alpha moves a transparent sprite. The model belongs to the Wan service, which has it for transparent videos of any kind.

In the tool's workflow, a node stands for it that ComfyUI doesn't know. Here Wan makes the video, its frames become a sheet in ComfyUI's
input folder, and nodes that read that sheet take the place of the node."""

from __future__ import annotations

import asyncio
import copy
import io
import math
import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from PIL import Image, UnidentifiedImageError

from .tools import ALPHA, is_link

SIZE, WIDE = 640, (832, 480)  # what a video is like: about as many pixels each way
PIXEL_ART = 256               # as in Wan's clips.py: up to this size, a picture keeps its hard edges when it is made larger
POLL = 1.0
GONE_AFTER = 30               # questions in a row that stay without an answer
Say = Callable[..., None]


class AlphaError(Exception):
    """The message is for people."""


def is_needed(graph: dict[str, Any]) -> bool:
    return any(node["class_type"] == ALPHA for node in graph.values())


def _size(picture: Image.Image) -> tuple[int, int]:
    left, top, right, bottom = picture.getchannel("A").getbbox()
    shape = (right - left) / (bottom - top)
    return WIDE if shape > 1.5 else WIDE[::-1] if shape < 1 / 1.5 else (SIZE, SIZE)


def _scale(picture: Image.Image, size: tuple[int, int], room: float) -> tuple[float, int, int]:
    """How large Wan makes each pixel of the picture, and where the first one begins (``_centred`` in its clips.py)."""
    left, top, right, bottom = picture.getchannel("A").getbbox()
    w, h = right - left, bottom - top
    k = min(size[0] * (1 - 2 * room) / w, size[1] * (1 - 2 * room) / h)
    if k >= 2 and max(w, h) <= PIXEL_ART:
        k = math.floor(k)
    return k, (size[0] - max(1, round(w * k))) // 2, (size[1] - max(1, round(h * k))) // 2


def make_sheet(archive: bytes, k: float, x: int, y: int) -> tuple[Image.Image, int, int, int, int]:
    """All frames in one picture, cut to what is used of them. Returns it with its rows and columns, and the size of a frame in the sprite's own pixels."""
    with zipfile.ZipFile(io.BytesIO(archive)) as files:
        frames = [Image.open(io.BytesIO(files.read(name))).convert("RGBA") for name in sorted(files.namelist()) if name.lower().endswith(".png")]
    if not frames:
        raise AlphaError("Wan's video has no frames")
    boxes = [box for f in frames if (box := f.getchannel("A").point(lambda a: 255 * (a > 8)).getbbox())]
    if not boxes:
        raise AlphaError("There is nothing to see in Wan's video. Try another seed")
    left, top, right, bottom = (pick(sides) for pick, sides in zip((min, min, max, max), zip(*boxes)))
    if k != int(k):  # no pixels to keep in line
        box = left, top, right, bottom
    else:
        k = int(k)
        first, above = x % k, y % k  # where the first whole pixel begins
        box = tuple(start + pick((side - start) / k) * k for pick, side, start in ((math.floor, left, first), (math.floor, top, above), (math.ceil, right, first), (math.ceil, bottom, above)))
    width, height = box[2] - box[0], box[3] - box[1]
    columns = math.ceil(math.sqrt(len(frames)))
    rows = math.ceil(len(frames) / columns)
    sheet = Image.new("RGBA", (columns * width, rows * height))
    for i in range(rows * columns):  # the last one fills what is left, so that no empty frame is chosen
        sheet.paste(frames[min(i, len(frames) - 1)].crop(box), (i % columns * width, i // columns * height))
    return sheet, rows, columns, max(4, round(width / k)), max(4, round(height / k))


def put_in(graph: dict[str, Any], sheet: str, rows: int, columns: int, width: int, height: int) -> dict[str, Any]:
    """The workflow with the sheet in place of the node."""
    graph = copy.deepcopy(graph)
    number = next(n for n, node in graph.items() if node["class_type"] == ALPHA)
    given = {1: width, 2: height, 3: graph[number]["inputs"]["loop"]}
    for node in graph.values():
        for name, value in node["inputs"].items():
            if is_link(value) and value[0] == number and value[1] in given:
                node["inputs"][name] = given[value[1]]
    picture, joined = (str(max(int(n) for n in graph) + i) for i in (1, 2))
    title = graph[number].get("_meta", {"title": "Movement"})
    graph[picture] = {"class_type": "LoadImage", "inputs": {"image": sheet}, "_meta": {"title": "Frames"}}
    graph[joined] = {"class_type": "JoinImageWithAlpha", "inputs": {"image": [picture, 0], "alpha": [picture, 1]}, "_meta": {"title": "Frames (RGBA)"}}
    graph[number] = {"class_type": "SK_SliceSheet", "inputs": {"sheet": [joined, 0], "rows": rows, "columns": columns, "inset": 0, "order": "row_major"}, "_meta": title}
    return graph


class Alpha:
    def __init__(self, gateway_url: str, input_dir: Path, client: httpx.AsyncClient):
        self.url, self.input_dir, self.client = f"{gateway_url}/api/wan", input_dir, client

    async def animate(self, graph: dict[str, Any], say: Say) -> tuple[dict[str, Any], Path]:
        """A workflow that ComfyUI can run, and the sheet that it needs until then. ``say(message, step, total)``."""
        inputs = next(node["inputs"] for node in graph.values() if node["class_type"] == ALPHA)
        file, prompt = self.input_dir / graph[inputs["image"][0]]["inputs"]["image"], graph[inputs["prompt"][0]]["inputs"]["value"]
        size, (k, x, y) = await asyncio.to_thread(self._look, file, inputs["room"])
        options = {"prompt": prompt, "width": size[0], "height": size[1], "seconds": inputs["seconds"], "margin": inputs["room"], "transparent": "on",
                   "fast": str(inputs["fast"]).lower(), "seed": inputs["noise_seed"], "loop": "false", "preview": "false"}
        say("Asking Wan to move the sprite", 0, 0)
        # The answer comes when it is Wan's turn on the GPU, which can take as long as the work of others.
        job = (await self._ask("POST", "/image-to-video", timeout=httpx.Timeout(None, connect=10), data=options, files={"image": ("sprite.png", await asyncio.to_thread(file.read_bytes), "image/png")})).json()
        try:
            await self._follow(job["id"], say)
        except asyncio.CancelledError:
            try:
                await self._ask("DELETE", f"/jobs/{job['id']}")
            except AlphaError:
                pass  # it isn't there any more
            raise
        archive = await self._ask("GET", f"/jobs/{job['id']}/videos/0", params={"format": "zip"}, timeout=300)
        return await asyncio.to_thread(self._put, graph, archive.content, k, x, y)

    @staticmethod
    def _look(file: Path, room: float) -> tuple[tuple[int, int], tuple[float, int, int]]:
        try:
            with Image.open(file) as opened:
                picture = opened.convert("RGBA")
        except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as e:
            raise AlphaError("The sprite can't be read") from e
        low, high = picture.getchannel("A").getextrema()
        if high == 0:
            raise AlphaError("The sprite is empty")
        if low > 250:
            raise AlphaError("This sprite has a background. Cut it out first, for example with tool 04 and a transparent background, or use tool 10, which animates any sprite")
        size = _size(picture)
        return size, _scale(picture, size, room)

    def _put(self, graph: dict[str, Any], archive: bytes, k: float, x: int, y: int) -> tuple[dict[str, Any], Path]:
        try:
            sheet, *shape = make_sheet(archive, k, x, y)
        except (zipfile.BadZipFile, UnidentifiedImageError, OSError) as e:
            raise AlphaError("Wan's frames can't be read") from e
        file = self.input_dir / f".alpha_{uuid.uuid4().hex[:8]}.png"
        sheet.save(file, compress_level=1)
        return put_in(graph, file.name, *shape), file

    async def _follow(self, job_id: str, say: Say) -> None:
        silent = 0
        while True:
            try:
                job = (await self._ask("GET", f"/jobs/{job_id}")).json()
                silent = 0
            except AlphaError as e:
                silent += 1
                if silent >= GONE_AFTER or getattr(e, "status", 0) == 404:
                    raise AlphaError("Wan stopped in the middle of the work. Most often the computer ran out of memory (RAM)") from e
                job = {}
            match job.get("status"):
                case "done":
                    return
                case "error" | "cancelled":
                    raise AlphaError(f"Wan couldn't move the sprite: {job.get('error') or 'it was cancelled there'}")
                case "queued":
                    say("Waiting for Wan", 0, 0)
                case "running":
                    progress = job.get("progress") or {}
                    say(f"Wan: {job.get('message') or 'moving the sprite'}", progress.get("step") or 0, progress.get("total") or 0)
            await asyncio.sleep(POLL)

    async def _ask(self, method: str, path: str, **more: Any) -> httpx.Response:
        try:
            answer = await self.client.request(method, self.url + path, **more)
        except httpx.HTTPError as e:
            raise AlphaError("AI Studio's gateway can't be reached, and this tool needs Wan") from e
        if answer.is_success:
            return answer
        try:
            detail = answer.json().get("detail")
        except (ValueError, AttributeError):
            detail = None
        if answer.status_code == 503 or answer.status_code == 404 and method == "POST":
            detail = "This tool needs the Wan service, which isn't running. Start it, or use tool 10, which animates any sprite"
        error = AlphaError(str(detail or f"Wan answers {answer.status_code}"))
        error.status = answer.status_code
        raise error
