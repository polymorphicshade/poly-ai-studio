"""Puts the videos of a plot into one: a column for each X value, a row for each Y value, and for each Z
value another block of rows below. They play side by side, and the shorter ones hold their last frame."""

import json
import os
import random
import textwrap
import time

import cv2
import imageio
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from modules.pipelines.metadata_utils import create_metadata

MAX_SIDE = 3840  # H.264 decoders stop at about 4096 pixels
INK, PAPER = (235, 235, 235), (24, 24, 27)


def timestamp_id() -> str:
    """An output ID like the ones the worker names its files with."""
    now = time.time()
    return f"{time.strftime('%y%m%d_%H%M%S', time.localtime(now))}_{int(now * 1000) % 1000:03d}_{random.randint(0, 9999)}"


class _Clip:
    """A video's frames in a given size (width, height); the last one stays when it is over."""

    def __init__(self, path, size):
        self.capture, self.size, self.frame = cv2.VideoCapture(path), size, None

    def next(self) -> bool:
        ok, frame = self.capture.read()
        if ok:
            if (frame.shape[1], frame.shape[0]) != self.size:
                frame = cv2.resize(frame, self.size, interpolation=cv2.INTER_AREA)
            self.frame = frame[:, :, ::-1]
        return ok


def _label(draw, box, text, font, chars):
    """Text in the middle of a box, on up to four lines"""
    lines = textwrap.wrap(str(text), max(4, chars), max_lines=4, placeholder=" …") or [""]
    x0, y0, x1, y1 = box
    draw.multiline_text(((x0 + x1) / 2, (y0 + y1) / 2), "\n".join(lines), fill=INK, font=font, anchor="mm", align="center")


def _size(path):
    capture = cv2.VideoCapture(path)
    try:
        width, height = (int(capture.get(p)) for p in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
        if not width or not height:
            raise RuntimeError(f"Could not read {os.path.basename(path)}")
        return width, height, capture.get(cv2.CAP_PROP_FPS) or 30
    finally:
        capture.release()


def assemble(videos: dict, axes: list, path: str, crf: int = 16) -> Image.Image:
    """Write the plot of ``videos`` ({(x, y, z): path}; missing ones stay empty) to ``path``.

    ``axes``: up to three of {"label": "Steps", "values": ["15", "20"]}, for X, Y and Z. Returns the first frame.
    """
    if not videos:
        raise RuntimeError("None of the plot's videos could be made")
    axes = [*axes, *[None] * (3 - len(axes))]
    columns, rows, blocks = (len(a["values"]) if a else 1 for a in axes)
    width, height, fps = _size(next(iter(videos.values())))
    # The labels' room, in the videos' own scale; everything is scaled down together if it gets too large.
    unit = max(18, width // 24)
    left, top, gap = (unit * 7 if axes[1] else 0), unit * 3, 4
    gaps = columns * gap, blocks * rows * gap
    full = left + columns * width, blocks * (top + rows * height + (unit * 2 if axes[2] else 0))
    scale = min(1.0, *((MAX_SIDE - g) / side for g, side in zip(gaps, full)))
    width, height, unit, left, top = (int(v * scale) // 2 * 2 for v in (width, height, unit, left, top))
    width, height, unit = max(16, width), max(16, height), max(2, unit)
    heading = unit * 2 if axes[2] else 0
    block = heading + top + rows * (height + gap)
    canvas = Image.new("RGB", (max(16, left + columns * (width + gap)) // 2 * 2, blocks * block // 2 * 2), PAPER)
    draw, font = ImageDraw.Draw(canvas), ImageFont.load_default(max(8, int(unit * 0.75)))
    places = {}
    for z in range(blocks):
        y0 = z * block + heading
        if axes[2]:
            _label(draw, (0, z * block, canvas.width, y0), f"{axes[2]['label']}: {axes[2]['values'][z]}", font, canvas.width // max(1, unit // 2))
        for x in range(columns):
            x0 = left + x * (width + gap)
            _label(draw, (x0, y0, x0 + width, y0 + top), f"{axes[0]['label']}: {axes[0]['values'][x]}", font, int(width / (unit * 0.45)))
            for y in range(rows):
                places[x, y, z] = x0, y0 + top + y * (height + gap)
        for y in range(rows if axes[1] else 0):
            y1 = y0 + top + y * (height + gap)
            _label(draw, (0, y1, left, y1 + height), f"{axes[1]['label']}: {axes[1]['values'][y]}", font, int(left / (unit * 0.45)))
    for cell, (x0, y0) in places.items():
        if cell not in videos:
            _label(draw, (x0, y0, x0 + width, y0 + height), "Not made", font, 12)

    frame, first = np.array(canvas), None
    clips = {cell: _Clip(video, (width, height)) for cell, video in videos.items() if cell in places}
    with imageio.get_writer(path, fps=fps, codec="libx264", quality=None, macro_block_size=2, pixelformat="yuv420p",
                            ffmpeg_params=["-crf", str(int(crf))]) as writer:
        while any([clip.next() for clip in clips.values()]):  # a list: every clip moves on
            for cell, clip in clips.items():
                if clip.frame is not None:
                    x0, y0 = places[cell]
                    frame[y0:y0 + height, x0:x0 + width] = clip.frame
            if first is None:
                first = Image.fromarray(frame.copy())
            writer.append_data(frame)
    for clip in clips.values():
        clip.capture.release()
    if first is None:
        raise RuntimeError("The plot's videos have no frames")
    return first


def make_grid(job, children, settings) -> tuple[str, str]:
    """Make the video of a grid job from its finished jobs: (output ID, path)."""
    videos = {tuple([*c.params["plot_cell"], 0, 0][:3]): c.result for c in children
              if c.status.value == "completed" and c.result and os.path.isfile(c.result)}
    output_id = timestamp_id()
    folder = settings.get("output_dir")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{output_id}_plot.mp4")
    first = assemble(videos, job.params["plot"], path, settings.get("mp4_crf", 16))
    if settings.get("save_metadata"):
        first.save(os.path.join(folder, f"{output_id}.png"))
        record = (create_metadata(job.params, output_id, settings) or {}) | {"plot": job.params["plot"]}
        with open(os.path.join(settings.get("metadata_dir"), f"{output_id}.json"), "w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
    return output_id, path
