"""Makes the finished video out of a timeline.

It is made piece by piece: one for each clip, and one for each transition. So it takes no more memory with a hundred clips than with
two. The pieces are encoded once and then joined as they are. The sound is mixed separately, for the whole length at once.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import titles
from .ffmpeg import NO_WINDOW, Stopped, ffmpeg, run
from .media import COLOURS
from .models import Clip, Sound, Timeline
from .timeline import Canvas, Media, Placed, Segment, Shown, place, segments

RATE = 48000                  # samples of sound per second
QUALITY = {"high": 17, "medium": 22, "small": 28}
XFADE = {"fade": "fade", "black": "fadeblack", "wipe": "wipeleft", "slide": "slideleft"}
FAILED = "The video could not be made"


def fit_filter(width: int, height: int, matrix: str, canvas: Canvas, fit: str) -> str:
    w, h = canvas.width, canvas.height
    how = f"flags=lanczos:in_color_matrix={matrix}:out_color_matrix=bt709:out_range=tv"
    # The model's sizes are not exactly of the shape of the video that it changed. Nobody sees that, but a black line would stand out.
    if abs(width / height / (w / h) - 1) < 0.025:
        return f"scale={w}:{h}:{how}"
    if fit == "cover":
        return f"scale={w}:{h}:force_original_aspect_ratio=increase:{how},crop={w}:{h}"
    return f"scale={w}:{h}:force_original_aspect_ratio=decrease:{how},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"


def _picture(shown: Shown, item: dict, file: Path, canvas: Canvas, fit: str) -> tuple[list[str], str]:
    """The input, and the filters that make exactly its frames out of it."""
    clip, fps, seconds = shown.clip, canvas.fps, float(shown.count / canvas.fps)
    end = f"{fit_filter(item['width'], item['height'], item.get('matrix', 'auto'), canvas, fit)},setsar=1,format=yuv420p,tpad=stop_mode=clone:stop=-1,trim=end_frame={shown.count},setpts=PTS-STARTPTS"
    if item["kind"] == "image":
        return ["-loop", "1", "-framerate", str(fps), "-t", f"{seconds + 1:.4f}", "-i", str(file)], end
    start = clip.start + float(shown.skip / fps) * clip.speed
    chain = f"setpts=(PTS-STARTPTS)/{clip.speed:g},"
    if clip.smooth and item["fps"] * clip.speed < float(fps) * 0.95:
        chain += f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1,"
    return ["-ss", f"{start:.4f}", "-t", f"{seconds * clip.speed + 0.5:.4f}", "-i", str(file)], f"{chain}fps={fps}:start_time=0,{end}"


def _segment(segment: Segment, timeline: Timeline, media: Media, file_of: Callable[[str], Path], canvas: Canvas, pictures: dict[str, Path], total: int) -> tuple[list[str], str]:
    """The inputs and the filters for one piece."""
    fps, inputs, graph = canvas.fps, [], []
    for i, shown in enumerate(segment.clips):
        more, chain = _picture(shown, media[shown.clip.media], file_of(shown.clip.media), canvas, timeline.fit)
        inputs += more
        graph.append(f"[{i}:v:0]{chain}[c{i}]")
    now = "c0"
    if len(segment.clips) == 2:
        graph.append(f"[c0][c1]xfade=transition={XFADE[segment.clips[1].clip.transition]}:duration={float(segment.count / fps):.5f}:offset=0[x]")
        now = "x"
    begins, count = float(segment.first / fps), len(segment.clips)
    ends = begins + float(segment.count / fps)
    for title in timeline.titles:
        if title.at >= ends or title.at + title.seconds <= begins:
            continue
        inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{ends - begins + 1:.4f}", "-i", str(pictures[title.id])]
        fade, offset = min(titles.FADE, title.seconds / 3), begins - title.at
        # On the title's own clock, which can begin before this piece or after it.
        graph.append(f"[{count}:v:0]format=rgba,setpts=PTS+({offset:.5f})/TB,fade=t=in:st=0:d={fade:.3f}:alpha=1,"
                     f"fade=t=out:st={title.seconds - fade:.3f}:d={fade:.3f}:alpha=1,setpts=PTS-({offset:.5f})/TB[t{count}]")
        graph.append(f"[{now}][t{count}]overlay=eof_action=pass[o{count}]")
        now, count = f"o{count}", count + 1
    last = []
    first = timeline.clips[0]
    if segment.first == 0 and first.transition != "cut":
        last.append(f"fade=t=in:st=0:d={min(first.seconds, ends / 2):.3f}")
    if timeline.ending and segment.first + segment.count == total:
        fade = min(timeline.ending, ends - begins)
        last.append(f"fade=t=out:st={ends - begins - fade:.3f}:d={fade:.3f}")
    graph.append(f"[{now}]{','.join([*last, 'format=yuv420p'])}[v]")
    return inputs, ";".join(graph)


def _tempo(speed: float) -> list[str]:
    """One filter does at most half the speed."""
    return ["atempo=0.5", f"atempo={speed / 0.5:g}"] if speed < 0.5 else [f"atempo={speed:g}"] if speed != 1 else []


def _add(mix: np.ndarray, at: float, file: Path, part: Clip | Sound, seconds: float, speed: float, fades: tuple[float, float], stopped: Callable[[], bool]) -> None:
    """Adds a sound to the mix. ``at``: where it begins there, in seconds."""
    begins = round(at * RATE)
    left = min(round(seconds * RATE), len(mix) - begins)
    if left <= 0 or part.volume == 0:
        return
    chain = ["aresample=async=1:first_pts=0", *_tempo(speed), f"volume={part.volume:g}"]
    if fades[0]:
        chain.append(f"afade=t=in:st=0:d={fades[0]:.4f}:curve=qsin")
    if fades[1]:
        chain.append(f"afade=t=out:st={max(0.0, seconds - fades[1]):.4f}:d={fades[1]:.4f}:curve=qsin")
    command = [ffmpeg(), "-hide_banner", "-loglevel", "error", "-ss", f"{part.start:.4f}", "-t", f"{part.end - part.start:.4f}", "-i", str(file), "-map", "0:a:0", "-vn",
               "-af", ",".join(chain), "-f", "f32le", "-ac", "2", "-ar", str(RATE), "-"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        while left > 0 and (data := process.stdout.read(8 * RATE)):
            if stopped():
                raise Stopped
            samples = np.frombuffer(data[: len(data) // 8 * 8], "<f4").reshape(-1, 2)[:left]
            mix[begins : begins + len(samples)] += samples
            begins, left = begins + len(samples), left - len(samples)
    finally:
        process.stdout.close()
        process.kill()
        process.wait()


def _mix(target: Path, placed: list[Placed], timeline: Timeline, media: Media, file_of: Callable[[str], Path], canvas: Canvas, total: int, stopped: Callable[[], bool]) -> bool:
    """All of the sound, in a file of plain numbers that needs no memory. False if there is none."""
    seconds = float(total / canvas.fps)
    mix = None
    for i, now in enumerate(placed):
        clip = now.clip
        if not media[clip.media]["audio"] or clip.volume == 0:
            continue
        mix = np.memmap(target, "<f4", "w+", shape=(round(seconds * RATE), 2)) if mix is None else mix
        lasts = float(now.frames / canvas.fps)
        fade_in = float(now.lead / canvas.fps) if i else min(clip.seconds, lasts / 2) if clip.transition != "cut" else 0.0
        fade_out = float(placed[i + 1].lead / canvas.fps) if i + 1 < len(placed) else min(timeline.ending, lasts)
        _add(mix, float(now.first / canvas.fps), file_of(clip.media), clip, lasts, clip.speed, (fade_in, fade_out), stopped)
    for sound in timeline.sounds:
        if sound.at >= seconds or sound.volume == 0:
            continue
        mix = np.memmap(target, "<f4", "w+", shape=(round(seconds * RATE), 2)) if mix is None else mix
        lasts = min(sound.end - sound.start, seconds - sound.at)
        # Where the video fades to black, the music does too.
        fade_out = max(sound.fade_out, timeline.ending if sound.at + (sound.end - sound.start) > seconds - timeline.ending else 0)
        _add(mix, sound.at, file_of(sound.media), sound, lasts, 1, (min(sound.fade_in, lasts), min(fade_out, lasts)), stopped)
    if mix is None:
        return False
    mix.flush()
    return True


def export(timeline: Timeline, media: Media, file_of: Callable[[str], Path], canvas: Canvas, quality: str, folder: Path, target: Path,
           progress: Callable[[int, int], None] = lambda done, total: None, stopped: Callable[[], bool] = lambda: False) -> float:
    """``folder``: for the pieces, about as large as the video, and the sound. Returns the length in seconds."""
    placed = place(timeline.clips, canvas.fps)
    pieces, total = segments(placed), placed[-1].first + placed[-1].frames
    pictures = {}
    for title in timeline.titles:
        pictures[title.id] = folder / f"title-{title.id}.png"
        titles.draw(title, canvas.width, canvas.height).save(pictures[title.id])
    names = []
    for i, piece in enumerate(pieces):
        inputs, graph = _segment(piece, timeline, media, file_of, canvas, pictures, total)
        names.append(f"piece-{i:04}.mp4")
        # 120000 can be divided by all frame rates, so that no piece is a little longer than its frames.
        run(*inputs, "-filter_complex", graph, "-map", "[v]", "-an", "-frames:v", piece.count, "-r", canvas.fps, "-c:v", "libx264", "-preset", "fast", "-crf", QUALITY[quality],
            "-g", max(1, round(canvas.fps * 2)), "-pix_fmt", "yuv420p", *COLOURS, "-video_track_timescale", 120000, folder / names[-1],
            what=FAILED, on_frame=lambda done, before=piece.first: progress(min(total, before + done), total), stopped=stopped)
    (folder / "pieces.txt").write_text("".join(f"file '{name}'\n" for name in names), "utf-8")
    sound = []
    if _mix(folder / "sound.raw", placed, timeline, media, file_of, canvas, total, stopped):
        sound = ["-f", "f32le", "-ar", RATE, "-ac", 2, "-i", folder / "sound.raw"]
    how = ["-map", "1:a:0", "-af", "alimiter=limit=0.97:level=false", "-c:a", "aac", "-b:a", "192k"] if sound else []
    run("-f", "concat", "-safe", 0, "-i", folder / "pieces.txt", *sound, "-map", "0:v:0", "-c:v", "copy", *how, "-movflags", "+faststart", target, what=FAILED, stopped=stopped)
    progress(total, total)
    return float(total / canvas.fps)
