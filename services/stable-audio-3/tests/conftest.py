import io
import json
from urllib.parse import unquote

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from poly_stable_audio.api import create_app
from poly_stable_audio.backends.mock import MockBackend
from poly_stable_audio.config import Settings
from poly_stable_audio.engine import Engine


@pytest.fixture
def engine():
    return Engine(Settings(backend="mock"), MockBackend())


@pytest.fixture
def client(engine):
    return TestClient(create_app(engine))


def make_wav(seconds=4.0, rate=44100, channels=2, level=0.5) -> bytes:
    """A constant, so that it is easy to see where the original is."""
    out = io.BytesIO()
    sf.write(out, np.full((round(seconds * rate), channels), level, dtype=np.float32), rate, format="WAV", subtype="PCM_16")
    return out.getvalue()


def read(response) -> tuple[np.ndarray, dict]:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "audio/wav"
    audio, rate = sf.read(io.BytesIO(response.content), always_2d=True)
    assert rate == 44100 and audio.shape[1] == 2
    return audio, json.loads(unquote(response.headers["x-tts-metadata"]))
