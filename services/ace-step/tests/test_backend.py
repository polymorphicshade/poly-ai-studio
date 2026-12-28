"""What reaches ACE-Step, with stand-ins for torch and for its code: neither is installed for the tests."""

import json
import sys
import types
from dataclasses import dataclass, field

import numpy as np
import pytest
import soundfile as sf

from poly_ace_step.backends import BackendError, OutOfMemoryError, Request, Song, create_backend
from poly_ace_step.backends import ace_step as module
from poly_ace_step.config import Settings
from poly_ace_step.progress import Cancelled, Progress, _current

CLIP = (np.full((4 * 8000, 2), 0.25, dtype=np.float32), 8000)


class Tensor(np.ndarray):
    def float(self):
        return self

    cpu = numpy = float


class Handler:
    made: list = []
    answer = ("ok", True)

    def initialize_service(self, **kwargs):
        Handler.made.append(kwargs)
        return Handler.answer

    def generate_instruction(self, *args):
        return args


class Planner:
    def initialize(self, *args, **kwargs):
        self.args = args, kwargs
        return "ok", True

    def unload(self):
        self.args = None


@dataclass
class Result:
    success: bool = True
    error: str = ""
    status_message: str = ""
    audios: list = field(default_factory=lambda: [{"tensor": np.zeros((2, 480)).view(Tensor), "sample_rate": 48000}])
    extra_outputs: dict = field(default_factory=dict)


class Library:
    """acestep.inference"""

    def __init__(self):
        self.result, self.calls, self.files = Result(), [], {}

    def GenerationParams(self, **kwargs):
        return kwargs

    GenerationConfig = GenerationParams

    def generate_music(self, music, planner, params, config, save_dir=None):
        self.files = {k: sf.read(params[k], always_2d=True) for k in ("src_audio", "reference_audio") if k in params}
        self.calls.append((planner, params, config))
        return self.result

    def create_sample(self, planner, **kwargs):
        self.calls.append(kwargs)
        return types.SimpleNamespace(success=True, caption="c", lyrics="l", language="", bpm=90, keyscale="C major", timesignature=4, duration=61.0)

    format_sample = create_sample


@pytest.fixture
def library():
    return Library()


@pytest.fixture
def backend(monkeypatch, tmp_path, library):
    cuda = types.SimpleNamespace(is_available=lambda: True, is_initialized=lambda: False)
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(cuda=cuda))
    parts = {"handler": types.SimpleNamespace(AceStepHandler=Handler), "inference": library, "llm_inference": types.SimpleNamespace(LLMHandler=Planner)}
    monkeypatch.setitem(sys.modules, "acestep", types.SimpleNamespace(**parts))
    for name, part in parts.items():
        monkeypatch.setitem(sys.modules, f"acestep.{name}", part)
    monkeypatch.setenv("ACESTEP_CHECKPOINTS_DIR", "")  # restored afterwards
    monkeypatch.setenv("ACESTEP_PROJECT_ROOT", "")
    Handler.made, Handler.answer = [], ("ok", True)
    b = create_backend(Settings(backend="ace-step", data_dir=tmp_path))
    monkeypatch.setattr(b, "_download", lambda repo, folders: None)
    return b


def ask(backend, task="generate", song=Song("folk", "la la", bpm=90), model="turbo", **kwargs):
    return backend.make(Request(task=task, model=model, song=song, seed=5, steps=8, guidance=1.0, shift=3.0, **kwargs))


def test_generate(backend, library):
    library.result.extra_outputs = {"lm_metadata": {"bpm": 100, "keyscale": "D minor", "timesignature": "4", "duration": "95", "vocal_language": "en", "caption": "rich folk"}}
    sound, song = ask(backend, plan=True, reference=CLIP)
    planner, params, config = library.calls[-1]
    assert sound.shape == (480, 2) and planner.args[0][1] == "acestep-5Hz-lm-1.7B" and planner.args[1]["backend"] == "pt"
    assert song == Song("rich folk", "la la", "en", 90, "D minor", "4", 95.0)  # what was asked for goes first
    assert params["task_type"] == "text2music" and params["thinking"] and params["duration"] == -1 and params["vocal_language"] == "unknown"
    assert config == {"batch_size": 1, "use_random_seed": False, "seeds": [5], "audio_format": "wav"}
    audio, rate = library.files["reference_audio"]
    assert rate == 8000 and np.allclose(audio, CLIP[0]) and not params["instrumental"]


def test_the_tasks(backend, library):
    ask(backend, "cover", source=CLIP, similarity=0.7, keep_sound=0.2)
    planner, params, _ = library.calls[-1]
    assert planner is None and not params["use_cot_metas"] and params["audio_cover_strength"] == 0.7 and params["cover_noise_strength"] == 0.2
    ask(backend, "extend", source=CLIP, start=4, end=9)
    params = library.calls[-1][1]
    assert params["task_type"] == "repaint" and (params["repainting_start"], params["repainting_end"]) == (4, 9)
    assert params["chunk_mask_mode"] == "explicit" and params["enable_normalization"] is False
    ask(backend, "add", model="base", source=CLIP, tracks=["drums"])
    assert library.calls[-1][1]["instruction"] == ("lego", "drums")
    ask(backend, "complete", model="base", source=CLIP, tracks=["drums", "bass"])
    assert library.calls[-1][1]["instruction"] == ("complete", None, ["drums", "bass"])
    assert [m["config_path"] for m in Handler.made] == ["acestep-v15-turbo", "acestep-v15-base"]  # loaded once each
    assert backend.status()["loaded"] == ["base"] and backend.unload() == ["base"] and backend.status()["loaded"] == []
    assert backend.vram() is None  # doesn't touch the GPU by itself


def test_words(backend, library):
    assert backend.write("rain", True, None) == Song("c", "l", None, 90, "C major", "4", 61.0)
    assert library.calls[-1] == {"query": "rain", "instrumental": True, "vocal_language": None}
    backend.improve(Song("rock", "la", key="C major", seconds=30.0))
    assert library.calls[-1] == {"caption": "rock", "lyrics": "la", "user_metadata": {"keyscale": "C major", "duration": 30}}


@pytest.mark.parametrize("error, kind", [
    ("CUDA out of memory. Tried to allocate 2 GiB", OutOfMemoryError),
    ("Insufficient free VRAM: need ~9.0 GB", OutOfMemoryError),
    ("Error: bad shape\n\nTraceback:\n  File x", BackendError),
])
def test_errors_that_are_only_a_text(backend, library, error, kind):
    library.result = Result(success=False, error=error)
    with pytest.raises(kind) as e:
        ask(backend)
    assert "Traceback" not in str(e.value)
    Handler.answer = (error, False)
    backend.unload()
    with pytest.raises(kind):
        ask(backend)
    assert backend.status()["loaded"] == []


def test_downloads(backend, monkeypatch, tmp_path):
    asked, shards = [], {"a": "model-1.safetensors", "b": "model-2.safetensors"}

    def snapshot_download(repo, local_dir):
        asked.append(repo)
        folder = tmp_path / "checkpoints" / "acestep-v15-xl-turbo"
        (folder / "model.safetensors.index.json").write_text(json.dumps({"weight_map": shards}))
        (folder / f"model-{len(asked)}.safetensors").touch()

    monkeypatch.setitem(sys.modules, "huggingface_hub", types.SimpleNamespace(snapshot_download=snapshot_download))
    download = lambda: module.AceStepBackend._download(backend, "ACE-Step/acestep-v15-xl-turbo", ["acestep-v15-xl-turbo"])
    with pytest.raises(BackendError, match="isn't completely downloaded"):  # interrupted, then no internet
        download()
    download()
    download()
    assert len(asked) == 2 and not backend.downloaded("xl-turbo")  # the main repository isn't there
    (tmp_path / "checkpoints" / ".Ace-Step1.5.done").touch()
    for name in module.MAIN_FOLDERS:
        (tmp_path / "checkpoints" / name).mkdir()
        (tmp_path / "checkpoints" / name / "model.safetensors").touch()
    assert backend.downloaded("xl-turbo") and backend.downloaded("turbo") and not backend.downloaded("base")
    # Deleted in the file manager: it isn't there any more, whatever was noted, and downloads again.
    (tmp_path / "checkpoints" / "acestep-v15-xl-turbo" / "model-1.safetensors").unlink()
    assert not backend.downloaded("xl-turbo") and backend.downloaded("turbo")
    asked.clear()
    download()
    assert len(asked) == 1 and backend.downloaded("xl-turbo")


def test_without_the_real_thing(monkeypatch, tmp_path):
    monkeypatch.setenv("ACESTEP_CHECKPOINTS_DIR", "")
    monkeypatch.setenv("ACESTEP_PROJECT_ROOT", "")
    with pytest.raises(BackendError, match="mock"):
        create_backend(Settings(backend="ace-step", data_dir=tmp_path))


def test_steps_and_cancelling(backend, library, monkeypatch):
    """ACE-Step works in a thread of its own, and answers with a failure when something is raised there."""
    progress, seen = Progress(), []

    class Decoder:
        def register_forward_pre_hook(self, hook):
            self.hook = hook
            return types.SimpleNamespace(remove=lambda: None)

    decoder = Decoder()
    Handler.model = types.SimpleNamespace(decoder=decoder)

    def generate_music(*args, **kwargs):
        for step in range(8):
            if progress.cancelled:
                with pytest.raises(Cancelled):
                    decoder.hook()
                return Result(success=False, error="This was cancelled.")
            decoder.hook()
            seen.append(progress.about())
            progress.cancelled = step == 5
        return Result()

    monkeypatch.setattr(library, "generate_music", generate_music, raising=False)
    token = _current.set(progress)
    try:
        with pytest.raises(Cancelled):
            ask(backend)
    finally:
        _current.reset(token)
        del Handler.model
    assert len(seen) == 6 and seen[-1] == {"step": 5, "total": 8, "message": "Making the music"}
