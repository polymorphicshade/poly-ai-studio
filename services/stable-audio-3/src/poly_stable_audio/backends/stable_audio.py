"""Real backend: Stable Audio 3, from its source checkout (on PYTHONPATH; see the Dockerfile)."""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

import numpy as np

from ..config import Settings
from ..models import MODELS, Model, get_model
from ..progress import Progress, report, watching
from .base import SAMPLE_RATE, Backend, BackendError, Request

log = logging.getLogger(__name__.removeprefix("poly_"))


class StableAudioBackend(Backend):
    name = "stable-audio"

    def __init__(self, settings: Settings):
        try:
            import torch  # noqa: F401
            from stable_audio_3.model import StableAudioModel  # noqa: F401
        except ImportError as e:
            raise BackendError(
                f"Stable Audio 3 isn't installed ({e}). It needs the 'models' extra and a checkout of "
                "https://github.com/Stability-AI/stable-audio-3 on PYTHONPATH, as in the Dockerfile. "
                "Use --backend mock to try the app without it."
            ) from e
        self.settings = settings
        self._models: OrderedDict[str, Any] = OrderedDict()
        # One lock for loading and generation: a single GPU runs one job at a time.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ models

    def access(self, model_id: str) -> dict[str, Any]:
        from huggingface_hub import get_token, try_to_load_from_cache

        found = try_to_load_from_cache(MODELS[model_id].repo, "model.safetensors")
        return {"downloaded": isinstance(found, str), "token": bool(get_token())}

    def _model(self, model_id: str):
        from stable_audio_3.model import StableAudioModel

        if model_id in self._models:
            self._models.move_to_end(model_id)
            return self._models[model_id]
        while len(self._models) >= max(1, self.settings.max_loaded_models):
            evicted, _ = self._models.popitem(last=False)
            log.info("Unloading %s", evicted)
            self.free_memory()
        log.info("Loading %s", model_id)
        report(message="Loading the model")
        started = time.perf_counter()
        device = None if self.settings.device == "auto" else self.settings.device
        try:
            model = StableAudioModel.from_pretrained(model_id, device=device)
        except Exception as e:
            if type(e).__name__ == "OutOfMemoryError":
                raise  # see activity.py
            raise BackendError(explain(e, get_model(model_id))) from e
        log.info("Loaded %s in %.1fs", model_id, time.perf_counter() - started)
        self._models[model_id] = model
        return model

    def unload(self) -> list[str]:
        with self._lock:
            names = list(self._models)
            self._models.clear()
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
        return {"backend": self.name, "loaded": list(self._models)}

    # ------------------------------------------------------------------ generation

    def generate(self, request: Request) -> np.ndarray:
        with self._lock:
            model = self._model(request.model)
            done = 0

            def step(progress: Progress) -> None:
                nonlocal done
                progress.report(done, request.steps, "Making the sound")
                done += 1

            with watching(model, "dit", step):  # it runs once per step
                out = model.generate(**arguments(request), sample_size=model.model_config["sample_size"], disable_tqdm=True)
            sound = out[0].float().cpu().numpy().T
        return sound[:round(request.seconds * SAMPLE_RATE)]


def arguments(request: Request) -> dict[str, Any]:
    """What ``StableAudioModel.generate`` gets for a request."""
    import torch

    # Whole seconds only: with a fraction, the model gives loud noise (Stability-AI/stable-audio-3#124).
    # generate() cuts off what is too much.
    whole = math.ceil(request.seconds)
    args: dict[str, Any] = {"prompt": request.prompt, "duration": whole, "steps": request.steps, "seed": request.seed}
    if request.source is not None:
        source = (SAMPLE_RATE, torch.from_numpy(np.ascontiguousarray(request.source.T)))
        if request.regions:
            # The rest of the last second is the model's to fill, or it would have to lead into silence.
            regions = [*request.regions, *([(request.seconds, float(whole))] if whole > request.seconds else [])]
            args.update(inpaint_audio=source, inpaint_mask_start_seconds=[float(a) for a, _ in regions],
                        inpaint_mask_end_seconds=[float(b) for _, b in regions])
        else:
            args.update(init_audio=source, init_noise_level=request.strength)
    return args


def explain(error: Exception, model: Model) -> str:
    """Why a model didn't load. Mostly, the terms of its download page haven't been accepted yet."""
    names, seen = set(), error
    while seen is not None and len(names) < 10:
        names |= {c.__name__ for c in type(seen).__mro__}
        status = getattr(getattr(seen, "response", None), "status_code", None)
        names |= {"GatedRepoError"} if status in (401, 403) else set()
        seen = seen.__cause__ or seen.__context__
    if "GatedRepoError" in names:
        steps = f"accept them once at https://huggingface.co/{model.repo}"
        if os.environ.get("HF_TOKEN"):
            return (f"Hugging Face refused the download of {model.label}. Sign in with the account of your HF_TOKEN and {steps}. "
                    "If you have, check that the token is still valid and may read gated repositories.")
        return (f"{model.label} can only be downloaded by those who accept its terms. Sign in to Hugging Face, {steps}, make a token "
                "at https://huggingface.co/settings/tokens, set it as HF_TOKEN in AI Studio's .env file and run: docker compose up -d")
    if names & {"LocalEntryNotFoundError", "OfflineModeIsEnabled"}:
        return f"{model.label} isn't downloaded yet, and Hugging Face can't be reached. Connect to the internet and check that OFFLINE is 0."
    return f"{model.label} could not be loaded: {error}"
