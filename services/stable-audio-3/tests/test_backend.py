"""What reaches Stable Audio 3, with stand-ins for torch and for its code: neither is installed for the tests."""

import sys
import types

import numpy as np
import pytest

from poly_stable_audio.audio import keep_original
from poly_stable_audio.backends import BackendError, Request, create_backend
from poly_stable_audio.config import Settings
from poly_stable_audio.models import get_model
from poly_stable_audio.progress import Progress, _current


class Tensor(np.ndarray):
    def float(self):
        return self

    cpu = numpy = float


class FakeModel:
    loaded: list = []

    def __init__(self, name):
        self.name, self.model_config, self.calls = name, {"sample_size": 99}, []

    @classmethod
    def from_pretrained(cls, name, device=None):
        cls.loaded.append(name)
        return cls(name)

    def generate(self, **args):
        self.calls.append(args)
        return np.zeros((1, 2, args["duration"] * 44100), dtype=np.float32).view(Tensor)


@pytest.fixture
def backend(monkeypatch):
    cuda = types.SimpleNamespace(is_available=lambda: True, is_initialized=lambda: False)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda, from_numpy=lambda a: a))
    monkeypatch.setitem(sys.modules, "stable_audio_3", types.ModuleType("stable_audio_3"))
    monkeypatch.setitem(sys.modules, "stable_audio_3.model", types.SimpleNamespace(StableAudioModel=FakeModel))
    FakeModel.loaded = []
    return create_backend(Settings(max_loaded_models=2, backend="stable-audio"))


def ask(backend, model="small-sfx", seconds=2.4, **kwargs):
    out = backend.generate(Request(model=model, prompt="rain", seconds=seconds, seed=5, steps=8, **kwargs))
    return out, backend._models[model].calls[-1]


def test_the_model_only_gets_whole_seconds(backend):
    out, args = ask(backend)
    assert args == {"prompt": "rain", "duration": 3, "steps": 8, "seed": 5, "sample_size": 99, "disable_tqdm": True}
    assert out.shape == (round(2.4 * 44100), 2)


def test_a_recording(backend):
    source = np.zeros((round(2.4 * 44100), 2), dtype=np.float32)
    _, args = ask(backend, source=source, strength=0.4)
    assert args["init_audio"][0] == 44100 and args["init_audio"][1].shape == (2, len(source)) and args["init_noise_level"] == 0.4
    _, args = ask(backend, source=source, regions=[(0.5, 1)])
    assert "init_audio" not in args and args["inpaint_audio"][1].shape == (2, len(source))
    assert args["inpaint_mask_start_seconds"] == [0.5, 2.4] and args["inpaint_mask_end_seconds"] == [1, 3]


def test_the_oldest_model_makes_room(backend):
    for name in ("small-sfx", "small-music", "small-sfx", "medium"):
        ask(backend, name)
    assert FakeModel.loaded == ["small-sfx", "small-music", "medium"]
    assert backend.status()["loaded"] == ["small-sfx", "medium"]
    assert backend.unload() == ["small-sfx", "medium"] and backend.status()["loaded"] == []
    assert backend.vram() is None  # doesn't touch the GPU by itself


class GatedRepoError(Exception):
    pass


class LocalEntryNotFoundError(Exception):
    pass


@pytest.mark.parametrize("error, token, reasons", [
    (GatedRepoError(), "", ["https://huggingface.co/stabilityai/stable-audio-3-medium", "settings/tokens", "HF_TOKEN"]),
    (GatedRepoError(), "hf_x", ["account of your HF_TOKEN", "https://huggingface.co/stabilityai/stable-audio-3-medium"]),
    (LocalEntryNotFoundError(), "", ["can't be reached", "OFFLINE"]),
    (OSError("disk full"), "", ["Medium could not be loaded: disk full"]),
])
def test_why_a_model_does_not_load(backend, monkeypatch, error, token, reasons):
    def fail(name, device=None):
        if isinstance(error, OSError):
            raise error
        raise RuntimeError("wrapped") from error  # as transformers does

    monkeypatch.setenv("HF_TOKEN", token)
    monkeypatch.setattr(FakeModel, "from_pretrained", fail)
    with pytest.raises(BackendError) as e:
        ask(backend, "medium")
    assert all(r in str(e.value) for r in reasons)
    assert get_model("medium").repo.endswith("medium")


def test_without_the_real_thing():
    with pytest.raises(BackendError, match="mock"):
        create_backend(Settings(backend="stable-audio"))


def test_keeping_the_original_at_the_edges():
    original, made = np.zeros((1000, 2), dtype=np.float32), np.ones((1200, 2), dtype=np.float32)
    out = keep_original(original, made, [(0, 0.01), (0.98, 1.2)], rate=1000)[:, 0]
    assert (out[:10] == 1).all() and (out[50:940] == 0).all() and (out[980:] == 1).all()
    assert np.abs(np.diff(out)).max() < 0.05  # no clicks


def test_steps_are_counted(backend, monkeypatch):
    progress, seen, hooks = Progress(), [], []

    def generate(self, **args):
        for _ in range(args["steps"]):
            hooks[0]()
            seen.append((progress.step, progress.total))
        return np.zeros((1, 2, args["duration"] * 44100), dtype=np.float32).view(Tensor)

    monkeypatch.setattr(FakeModel, "generate", generate)
    monkeypatch.setattr(FakeModel, "dit", types.SimpleNamespace(
        register_forward_pre_hook=lambda hook: hooks.append(hook) or types.SimpleNamespace(remove=hooks.clear)), raising=False)
    token = _current.set(progress)
    try:
        backend.generate(Request(model="small-sfx", prompt="rain", seconds=1, seed=5, steps=3))
    finally:
        _current.reset(token)
    assert seen == [(0, 3), (1, 3), (2, 3)] and not hooks
