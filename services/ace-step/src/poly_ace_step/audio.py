"""Audio in and out (numpy, soundfile and ffmpeg only)."""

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


def save(audio: Audio, path: str) -> None:
    """For ACE-Step, which only takes files. It has to be stereo at most."""
    data, rate = audio
    sf.write(path, data[:, :2], rate, format="WAV", subtype="FLOAT")


def seconds(audio: Audio) -> float:
    data, rate = audio
    return len(data) / rate
