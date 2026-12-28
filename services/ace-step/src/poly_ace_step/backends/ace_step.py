"""Real backend: ACE-Step 1.5, from its source checkout (on PYTHONPATH; see the Dockerfile)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

import numpy as np

from .. import audio
from ..config import Settings
from ..models import INSTRUMENTAL, MAIN_REPO, MODELS, PLANNERS, get_model
from ..progress import Progress, current, report, watching
from .base import SAMPLE_RATE, Backend, BackendError, OutOfMemoryError, Request, Song

log = logging.getLogger(__name__.removeprefix("poly_"))

TASKS = {"generate": "text2music", "cover": "cover", "repaint": "repaint", "extend": "repaint", "extract": "extract", "add": "lego", "complete": "complete"}

MAIN_FOLDERS = ["acestep-v15-turbo", "vae", "Qwen3-Embedding-0.6B", "acestep-5Hz-lm-1.7B"]  # what MAIN_REPO has


class AceStepBackend(Backend):
    name = "ace-step"

    def __init__(self, settings: Settings):
        self.settings = settings
        # ACE-Step looks for its models here, and keeps a few notes about its speed.
        os.environ["ACESTEP_CHECKPOINTS_DIR"] = str(settings.checkpoints)
        os.environ["ACESTEP_PROJECT_ROOT"] = str(settings.data_dir)
        try:
            import torch  # noqa: F401
            from acestep import handler, inference, llm_inference  # noqa: F401
        except ImportError as e:
            raise BackendError(
                f"ACE-Step isn't installed ({e}). It needs the 'models' extra and a checkout of "
                "https://github.com/ace-step/ACE-Step-1.5 on PYTHONPATH, as in the Dockerfile. "
                "Use --backend mock to try the app without it."
            ) from e
        self._music: Any = None  # the AceStepHandler, with one music model at a time
        self._music_id = ""
        self._planner: Any = None
        # One lock for loading and generation: a single GPU runs one job at a time.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ models

    def downloaded(self, model_id: str) -> bool:
        model, root = MODELS[model_id], self.settings.checkpoints
        return self._done(MAIN_REPO).exists() and self._done(model.repo).exists() and all(complete(root / name) for name in (*MAIN_FOLDERS, model.folder))

    def _done(self, repo: str) -> Path:
        """Is written once a download is complete."""
        return self.settings.checkpoints / f".{repo.rpartition('/')[2]}.done"

    def _download(self, repo: str, folders: list[str]) -> None:
        """Gets a repository, unless it is there. ACE-Step can do this too, but it takes a sharded model for complete
        as soon as its index is there, and may turn to another site than Hugging Face."""
        done = self._done(repo)
        if done.exists() and all(complete(self.settings.checkpoints / name) for name in folders):  # models can be deleted in the file manager
            return
        from huggingface_hub import snapshot_download

        root = self.settings.checkpoints
        target = root if repo == MAIN_REPO else root / folders[0]
        target.mkdir(parents=True, exist_ok=True)
        log.info("Downloading %s", repo)
        report(message=f"Downloading {repo.rpartition('/')[2]}")
        try:
            snapshot_download(repo, local_dir=str(target))
        except Exception as e:
            raise BackendError(f"{repo} could not be downloaded: {e}. Check the internet connection, the free disk space, and that OFFLINE is 0.") from e
        # Without a connection, snapshot_download is content with whatever is there.
        missing = [name for name in folders if not complete(root / name)]
        if missing:
            raise BackendError(f"{repo} isn't completely downloaded yet, and Hugging Face can't be reached. Connect to the internet and check that OFFLINE is 0.")
        done.touch()

    def _load_music(self, model_id: str):
        from acestep.handler import AceStepHandler

        if self._music is not None and self._music_id == model_id:
            return self._music
        model = get_model(model_id)
        self._download(MAIN_REPO, MAIN_FOLDERS)
        self._download(model.repo, [model.folder])
        self._music, self._music_id = None, ""
        self.free_memory()
        log.info("Loading %s", model_id)
        report(message="Loading the model")
        started = time.perf_counter()
        handler = AceStepHandler()
        offload = self.settings.offload
        message, ok = handler.initialize_service(
            project_root=str(self.settings.data_dir), config_path=model.folder, device=self.settings.device,
            offload_to_cpu=offload, offload_dit_to_cpu=offload, prefer_source="huggingface")
        if not ok:
            raise failure(f"{model.label} could not be loaded", message)
        log.info("Loaded %s in %.1fs", model_id, time.perf_counter() - started)
        self._music, self._music_id = handler, model_id
        return handler

    def _load_planner(self):
        from acestep.llm_inference import LLMHandler

        if self._planner is not None:
            return self._planner
        folder, repo = PLANNERS[self.settings.planner]
        self._download(repo, [folder])
        log.info("Loading the planner (%s)", folder)
        report(message="Loading the planner")
        planner = LLMHandler()
        # "pt" is plain transformers. vLLM, ACE-Step's other choice, would claim a fixed share of the GPU for itself.
        message, ok = planner.initialize(str(self.settings.checkpoints), folder, backend="pt", device=self.settings.device,
                                         offload_to_cpu=self.settings.offload)
        if not ok:
            planner.unload()
            raise failure("The planner could not be loaded", message)
        self._planner = planner
        return planner

    def unload(self) -> list[str]:
        with self._lock:
            names = self.status()["loaded"]
            if self._planner is not None:
                self._planner.unload()
            self._music, self._music_id, self._planner = None, "", None
            self.free_memory()
        if names:
            log.info("Unloaded %s", ", ".join(names))
        return names

    def vram(self) -> Optional[dict[str, float]]:
        import torch

        # Asking CUDA would claim a few hundred MB in a process that hasn't used it yet.
        if not torch.cuda.is_initialized():
            return None
        free, total = torch.cuda.mem_get_info()
        return {"free_gb": round(free / 1024**3, 2), "total_gb": round(total / 1024**3, 2)}

    def free_memory(self) -> None:
        import ctypes
        import gc
        import sys

        import torch

        gc.collect()
        if torch.cuda.is_initialized():
            torch.cuda.empty_cache()
        if sys.platform.startswith("linux"):
            try:
                ctypes.CDLL("libc.so.6").malloc_trim(0)  # glibc keeps freed RAM otherwise
            except (OSError, AttributeError):
                pass

    def status(self) -> dict[str, Any]:
        return {"backend": self.name, "loaded": [*([self._music_id] if self._music is not None else []), *(["planner"] if self._planner is not None else [])]}

    # ------------------------------------------------------------------ music

    def make(self, request: Request) -> tuple[np.ndarray, Song]:
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        with self._lock, tempfile.TemporaryDirectory(prefix="ace-step-") as folder:
            music = self._load_music(request.model)
            planner = self._load_planner() if request.plan else None
            args = arguments(request)
            for name, clip in (("src_audio", request.source), ("reference_audio", request.reference)):
                if clip is not None:
                    args[name] = os.path.join(folder, f"{name}.wav")
                    audio.save(clip, args[name])
            args["instruction"] = music.generate_instruction(args["task_type"], *(
                (None, request.tracks) if request.task == "complete" else (request.tracks[0],) if request.tracks else ()))
            config = GenerationConfig(batch_size=1, use_random_seed=False, seeds=[request.seed], audio_format="wav")
            report(message="Planning the song" if planner else "Making the music")
            done = 0

            def step(progress: Progress) -> None:
                nonlocal done
                progress.report(done, request.steps, "Making the music")
                done += 1

            with watching(music, "model.decoder", step), watching(planner, "llm"):
                result = generate_music(music, planner, GenerationParams(**args), config, save_dir=None)
            current().check()  # it answers with a failure when it was stopped
            if not result.success or not result.audios:
                raise failure("ACE-Step could not make this", result.error or result.status_message)
            made = result.audios[0]
            if made["sample_rate"] != SAMPLE_RATE:
                raise BackendError(f"Unexpected sample rate: {made['sample_rate']}")
            sound = made["tensor"].float().cpu().numpy().T
            return np.ascontiguousarray(sound), planned(request, result.extra_outputs.get("lm_metadata"))

    # ------------------------------------------------------------------ words

    @contextmanager
    def _thinking(self) -> Iterator[Any]:
        """The planner, which can be stopped while it writes."""
        planner = self._load_planner()
        report(message="Writing")
        with watching(planner, "llm"):
            yield planner
        current().check()

    def write(self, idea: str, instrumental: bool, language: Optional[str]) -> Song:
        from acestep.inference import create_sample

        with self._lock, self._thinking() as planner:
            result = create_sample(planner, query=idea, instrumental=instrumental, vocal_language=language)
        return song_from(result)

    def improve(self, song: Song) -> Song:
        from acestep.inference import format_sample

        fixed = {"bpm": song.bpm, "keyscale": song.key, "timesignature": song.time_signature, "language": song.language,
                 "duration": int(song.seconds) if song.seconds else None}
        with self._lock, self._thinking() as planner:
            result = format_sample(planner, caption=song.caption, lyrics=song.lyrics, user_metadata={k: v for k, v in fixed.items() if v} or None)
        return song_from(result)


def complete(folder: Path) -> bool:
    """Whether all weights of a model are there."""
    for index in folder.glob("*.safetensors.index.json"):
        return all((folder / name).exists() for name in set(json.loads(index.read_text(encoding="utf-8"))["weight_map"].values()))
    return any(folder.glob("*.safetensors"))


def arguments(request: Request) -> dict[str, Any]:
    """ACE-Step's GenerationParams for a request, without the files."""
    song = request.song
    args: dict[str, Any] = {
        "task_type": TASKS[request.task], "caption": song.caption, "lyrics": song.lyrics, "instrumental": song.lyrics == INSTRUMENTAL,
        "vocal_language": song.language or "unknown", "bpm": song.bpm, "keyscale": song.key, "timesignature": song.time_signature,
        "duration": song.seconds or -1.0, "inference_steps": request.steps, "guidance_scale": request.guidance, "shift": request.shift,
        "seed": request.seed, "thinking": request.plan, "use_cot_metas": request.plan, "use_cot_caption": request.plan,
        "use_cot_language": request.plan and song.language is None,
    }
    if request.task == "cover":
        args.update(audio_cover_strength=request.similarity, cover_noise_strength=request.keep_sound)
    if request.task in ("repaint", "extend"):
        # The rest is copied from the original, so it must not be made louder or quieter as a whole.
        args.update(repainting_start=request.start, repainting_end=request.end, chunk_mask_mode="explicit",
                    repaint_strength=request.freedom, enable_normalization=False)
    return args


def planned(request: Request, metadata: Optional[dict]) -> Song:
    """The song with what the planner added."""
    song = request.song
    found = metadata or {}

    def get(*names: str) -> Any:
        return next((found[n] for n in names if found.get(n) not in (None, "", "N/A")), None)

    def number(value: Any, kind: type) -> Any:
        try:
            return kind(float(value))
        except (TypeError, ValueError):
            return None

    return Song(
        caption=get("caption") or song.caption, lyrics=song.lyrics,
        language=song.language or get("vocal_language", "language"), bpm=song.bpm or number(get("bpm"), int),
        key=song.key or str(get("keyscale") or ""), time_signature=song.time_signature or str(get("timesignature") or ""),
        seconds=song.seconds or number(get("duration"), float))


def song_from(result: Any) -> Song:
    if not result.success:
        raise failure("The planner could not write this", result.error or result.status_message)
    return Song(caption=result.caption, lyrics=result.lyrics, language=result.language or None, bpm=result.bpm, key=result.keyscale,
                time_signature=str(result.timesignature or ""), seconds=result.duration)


def failure(what: str, message: Optional[str]) -> RuntimeError:
    """ACE-Step answers with a text instead of an exception, sometimes with the whole traceback."""
    text = (message or "no reason given").strip()
    if "out of memory" in text.lower() or "insufficient free vram" in text.lower():
        return OutOfMemoryError(text)
    log.error("%s: %s", what, text)
    return BackendError(f"{what}: {text.partition('Traceback')[0].strip().splitlines()[0]}")
