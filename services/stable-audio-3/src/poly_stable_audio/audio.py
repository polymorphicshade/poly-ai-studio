"""Audio in and out, and joining a new part to the original (numpy, soundfile and soxr only)."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile

import numpy as np
import soundfile as sf

Audio = tuple[np.ndarray, int]  # (float32 [samples, channels], sample rate)


def load_audio(data: bytes) -> Audio:
    """Decode a file: WAV, FLAC, OGG and MP3 directly, anything else (M4A, videos, ...) with ffmpeg."""
    try:
        audio, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    except Exception:  # soundfile raises several types
        audio, rate = _ffmpeg(data)
    if not len(audio):
        raise ValueError("The audio file is empty.")
    return np.nan_to_num(audio), int(rate)


def _ffmpeg(data: bytes) -> Audio:
    refused = ValueError("The file has no audio that can be read. Use WAV, FLAC, OGG, MP3, M4A or a video with sound.")
    if not shutil.which("ffmpeg"):
        raise refused
    # A file and not a pipe: MP4 and M4A often have their index at the end. Only local files and the usual containers,
    # so that a playlist can't make ffmpeg open addresses or other files.
    fd, path = tempfile.mkstemp()
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        done = subprocess.run(
            ["ffmpeg", "-v", "error", "-nostdin", "-protocol_whitelist", "file,pipe",
             "-format_whitelist", "mov,matroska,aac,mp3,ogg,flac,wav,aiff,asf,avi,mpegts,mpeg,flv,caf,ac3",
             "-i", path, "-map", "0:a:0", "-ac", "2", "-f", "wav", "-c:a", "pcm_f32le", "pipe:1"],
            capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        raise refused from None
    finally:
        os.unlink(path)
    if done.returncode or not done.stdout:
        raise refused
    audio, rate = sf.read(io.BytesIO(done.stdout), dtype="float32", always_2d=True)
    return audio, rate


def to_wav_bytes(audio: np.ndarray, rate: int) -> bytes:
    out = io.BytesIO()
    sf.write(out, np.clip(audio, -1.0, 1.0), rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def to_stereo(audio: Audio, rate: int) -> np.ndarray:
    """The clip as stereo at another sample rate."""
    import soxr

    data, own = audio
    data = np.repeat(data, 2, axis=1) if data.shape[1] == 1 else data[:, :2]
    if own != rate:
        data = soxr.resample(data, own, rate)
    return np.asarray(data, dtype=np.float32)


def keep_original(original: np.ndarray, made: np.ndarray, regions: list[tuple[float, float]], rate: int,
                  fade: float = 0.03) -> np.ndarray:
    """``made``, with the original outside ``regions`` (seconds): the model only comes close to the parts it should
    leave alone. They blend into each other just outside of each region, where both sound the same."""
    n = len(made)
    share = np.zeros(n, dtype=np.float32)  # how much of what was made is heard
    ramp = max(1, int(fade * rate))
    up = np.linspace(0.0, 1.0, ramp, endpoint=False, dtype=np.float32)
    for start, end in regions:
        a, b = min(n, max(0, round(start * rate))), min(n, max(0, round(end * rate)))
        share[a:b] = 1.0
        head, tail = share[max(0, a - ramp):a], share[b:b + ramp]
        np.maximum(head, up[ramp - len(head):], out=head)
        np.maximum(tail, up[::-1][:len(tail)], out=tail)
    share[len(original):] = 1.0  # nothing to keep there
    source = np.zeros_like(made)
    source[:min(n, len(original))] = original[:n]
    return made * share[:, None] + source * (1.0 - share[:, None])
