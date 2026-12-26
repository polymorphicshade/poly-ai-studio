"""HTTP API for FramePack Studio, served at /api.

Every operation is a job: ``POST`` returns the job immediately (``202``) and clients poll
``GET /api/jobs/{id}``; pass ``wait=true`` to block until it finishes instead. Images and videos
are sent as multipart file fields, so the API is easy to drive with ``curl -F``.

Generation jobs run one at a time from the studio's queue, post-processing jobs on their own worker.
Interactive docs are at /api/docs.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import random
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
from fastapi import Body, Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from starlette.background import BackgroundTask

from diffusers_helper.bucket_tools import find_nearest_bucket
from modules import DUMMY_LORA_NAME, last_state, network, paths, plot
from modules.activity import BusyError
from modules.api_files import add_file_routes
from modules.last_frame import extract_last_frame
from modules.memory_management import memory_report
from modules.outputs import PREFIX, Outputs, read_metadata
from modules.sequence import MAX_POSES, MAX_SEQUENCE_IMAGES, draw
from modules.toolbox import presets as toolbox_presets
from modules.video_queue import JobType
from modules.api_jobs import (API_BASE_URL, MEDIA_TYPES, TERMINAL, PartOf, ToolResult, ToolWorker, describe_queue_job,
                              encode_preview, output_id, queue_files, queue_status)
from modules.version import APP_NAME, APP_VERSION

# ---------------------------------------------------------------------------- choices

GENERATE_MODELS = {"original": "Original", "f1": "F1"}
EXTEND_MODELS = {"original": "Video", "f1": "Video F1"}
LATENT_TYPES = {"noise": "Noise", "white": "White", "black": "Black", "green": "Green Screen"}
CACHES = ("magcache", "teacache", "none")

# The FramePack checkpoints (one per model family) and the parts every family shares.
MODEL_REPOS = {
    "original": ("lllyasviel/FramePackI2V_HY", "Original, Original with Endframe, Video, Sequence"),
    "f1": ("lllyasviel/FramePack_F1_I2V_HY_20250503", "F1, Video F1"),
    "hunyuan": ("hunyuanvideo-community/HunyuanVideo", "Text encoders, tokenizers and VAE (all types)"),
    "flux_redux": ("lllyasviel/flux_redux_bfl", "SigLIP image encoder (all types)"),
}

# name: (default, minimum, maximum, description)
OPTIONS = {
    "seconds": (6.0, 1.0, 120.0, "Video length in seconds"),
    "width": (640, 128, 768, "Width; the nearest supported bucket is used (with an image, its aspect ratio wins)"),
    "height": (640, 128, 768, "Height; the nearest supported bucket is used"),
    "steps": (25, 1, 100, "Sampling steps"),
    "cfg": (1.0, 1.0, 3.0, "Real CFG scale; above 1 roughly doubles the time"),
    "distilled_cfg": (10.0, 1.0, 32.0, "Distilled CFG scale"),
    "cfg_rescale": (0.0, 0.0, 1.0, "CFG re-scale"),
    "latent_window_size": (9, 1, 33, "Latent window size (experimental)"),
    "blend_sections": (4, 0, 10, "Sections to blend between timestamped prompts"),
    "magcache_threshold": (0.1, 0.01, 1.0, "MagCache error tolerance (lower = more estimated steps)"),
    "magcache_max_skips": (2, 1, 5, "MagCache: estimated steps allowed in a row"),
    "magcache_retention": (0.25, 0.0, 1.0, "MagCache: share of early steps never estimated"),
    "teacache_steps": (25, 1, 50, "TeaCache steps"),
    "teacache_threshold": (0.15, 0.01, 1.0, "TeaCache relative L1 threshold"),
    "end_frame_strength": (1.0, 0.05, 1.0, "How strongly the end frame guides the video"),
    "face_strength": (0.6, 0.0, 1.0, "How much the model looks at the face picture; needs face"),
    "context_frames": (5, 2, 10, "extend: frames of the input video used as context"),
}
INT_OPTIONS = {"width", "height", "steps", "latent_window_size", "blend_sections", "magcache_max_skips",
               "teacache_steps", "context_frames"}

# Keys in the presets file -> API option names.
PRESET_KEYS = {
    "prompt": "prompt", "n_prompt": "negative_prompt", "blend_sections": "blend_sections", "steps": "steps",
    "total_second_length": "seconds", "resolutionW": "width", "resolutionH": "height", "seed": "seed",
    "gs": "distilled_cfg", "cfg": "cfg", "rs": "cfg_rescale", "latent_window_size": "latent_window_size",
    "cache_type": "cache", "teacache_num_steps": "teacache_steps", "teacache_rel_l1_thresh": "teacache_threshold",
    "magcache_threshold": "magcache_threshold", "magcache_max_consecutive_skips": "magcache_max_skips",
    "magcache_retention_ratio": "magcache_retention", "latent_type": "latent_type",
    "end_frame_strength_original": "end_frame_strength", "combine_with_source": "combine_with_source",
    "num_cleaned_frames": "context_frames", "lora_values": "loras", "face_strength": "face_strength", "face_hold": "face_hold",
}

# More names, in the metadata files next to the videos.
METADATA_KEYS = PRESET_KEYS | {"negative_prompt": "negative_prompt", "end_frame_strength": "end_frame_strength", "loras": "loras",
                               "sequence_prompts": "prompts", "sequence_seconds": "segment_seconds", "chain_segments": "chain", "randomize": "randomize"}

# Of /randomize. name: (default, minimum, maximum, description)
RANDOMIZE = {
    "total_seconds": (30.0, 2.0, 600.0, "About how long the whole video gets"),
    "min_seconds": (2.5, 1.0, 60.0, "The shortest a part can be"),
    "max_seconds": (6.0, 1.0, 60.0, "The longest a part can be"),
    "stay": (0.15, 0.0, 1.0, "Share of the parts that start and end in the same pose, moving only a little"),
    "free": (0.15, 0.0, 1.0, "Share of the parts that only start in a pose and go where the model takes them. Never two in a row"),
}

PRESET_NAMES = {option: key for key, option in PRESET_KEYS.items()}
PRESET_TYPES = ("Original", "Original with Endframe", "F1", "Video", "Video with Endframe", "Video F1", "Sequence")

# name: (type or choices, minimum, maximum, description). What can be changed over the API; the rest comes from the environment.
SETTINGS = {
    "gpu_memory_preservation": (float, 1, 128, "VRAM in GB kept free for the VAE and other steps; raise it if they run out of memory"),
    "mp4_crf": (int, 0, 51, "MP4 compression: lower is better quality and a bigger file, 0 is lossless"),
    "clean_up_videos": (bool, None, None, "Delete the partial videos when a job finishes"),
    "save_metadata": (bool, None, None, "Write the settings and the start image next to every video. The Outputs page and loading settings from a file need them"),
    "toolbox_autosave_enabled": (bool, None, None, "Keep processed videos; off: they go to the temporary files, until POST /jobs/{id}/save"),
    "auto_cleanup_on_startup": (bool, None, None, "Delete the temporary files when the app starts"),
    "startup_model_type": (("", *PRESET_TYPES), None, None, "The generation type a new workspace starts with"),
    "startup_preset_name": (str, None, None, "The preset of that type a new workspace starts with"),
    "override_system_prompt": (bool, None, None, "Use system_prompt_template for the text encoder instead of the built-in one"),
    "system_prompt_template": (str, None, None, "The text encoder's template: JSON with 'template' and 'crop_start'"),
    "enhancer_prompt_template": (str, None, None, "What /enhance asks its model; {text_to_enhance} is replaced by the prompt, which otherwise goes at the end"),
}

INTERPOLATION = {"none": "No Interpolation", "2x": "2x Frames", "4x": "4x Frames"}
LOOP_TYPES = ("loop", "ping-pong")
EXPORT_FORMATS = {"mp4": "MP4", "webm": "WebM", "gif": "GIF"}
TILE_SIZES = (0, 256, 512)
FILTERS = {  # name: (default, minimum, maximum)
    "brightness": (0, -100, 100), "contrast": (1, 0, 3), "saturation": (1, 0, 3), "temperature": (0, -100, 100),
    "sharpen": (0, 0, 5), "blur": (0, 0, 5), "denoise": (0, 0, 10), "vignette": (0, 0, 100),
    "s_curve_contrast": (0, 0, 100), "film_grain_strength": (0, 0, 50),
}
POSTPROCESS_OPS = ("upscale", "interpolate", "filters", "loop", "export")


def filter_presets() -> dict:
    return toolbox_presets.filter_presets({name: default for name, (default, _, _) in FILTERS.items()})


def _api_names(options: dict) -> dict:
    """The app's own spelling of the cache and the latent type, as the API has it."""
    ui_to_api = {v.lower(): k for k, v in LATENT_TYPES.items()}
    return {k: ui_to_api.get(v.lower(), v.lower()) if k in ("cache", "latent_type") and isinstance(v, str) else v
            for k, v in options.items()}


def from_metadata(meta: dict) -> dict:
    """{"generation_type", "settings"} from a metadata file, in the shape of GET /last-state."""
    options = {METADATA_KEYS[k]: v for k, v in meta.items() if k in METADATA_KEYS and v is not None}
    if "cache" not in options and ("use_magcache" in meta or "use_teacache" in meta):
        options["cache"] = "magcache" if meta.get("use_magcache") else "teacache" if meta.get("use_teacache") else "none"
    for name, value in options.items():
        if (name in INT_OPTIONS or name == "seed") and isinstance(value, float):
            options[name] = int(value)
    if isinstance(meta.get("plot"), list):
        options["plot"] = {name: {"axis": a.get("axis"), "values": a.get("values")} for name, a in zip("xyz", meta["plot"]) if isinstance(a, dict)}
    kind = meta.get("model_type")
    return {"generation_type": kind if kind in PRESET_TYPES else None, "settings": _api_names(options)}


def _bad(message: str):
    raise HTTPException(400, message)


def _read_image(upload: UploadFile, name: str) -> np.ndarray:
    try:
        img = Image.open(io.BytesIO(upload.file.read()))
        img.load()
    except (UnidentifiedImageError, OSError) as e:
        _bad(f"'{name}' is not a readable image: {e}")
    return np.array(ImageOps.exif_transpose(img).convert("RGB"))


def _image(upload: UploadFile | None, name: str) -> np.ndarray | None:
    return _read_image(upload, name) if upload is not None and upload.filename else None


def _json(text: str | None, name: str):
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError as e:
        _bad(f"'{name}' is not valid JSON: {e}")


def _number(name: str, value, lo, hi, integer: bool):
    try:
        value = int(value) if integer else float(value)
    except (TypeError, ValueError):
        _bad(f"{name} must be a number")
    if not lo <= value <= hi:
        _bad(f"{name} must be between {lo} and {hi}")
    return value


def generation_options(
    prompt: str | None = Form(None, description="Prompt; timestamps give sections their own prompt, e.g. '[1s: waves] [3s: jumps]'"),
    negative_prompt: str | None = Form(None),
    seed: int | None = Form(None, description="Random seed; omit or -1 for a random one"),
    seconds: float | None = Form(None, description=OPTIONS["seconds"][3]),
    width: int | None = Form(None, description=OPTIONS["width"][3]),
    height: int | None = Form(None, description=OPTIONS["height"][3]),
    steps: int | None = Form(None),
    cfg: float | None = Form(None, description=OPTIONS["cfg"][3]),
    distilled_cfg: float | None = Form(None),
    cfg_rescale: float | None = Form(None),
    latent_window_size: int | None = Form(None),
    blend_sections: int | None = Form(None, description=OPTIONS["blend_sections"][3]),
    cache: str | None = Form(None, description="magcache, teacache or none"),
    magcache_threshold: float | None = Form(None),
    magcache_max_skips: int | None = Form(None),
    magcache_retention: float | None = Form(None),
    teacache_steps: int | None = Form(None),
    teacache_threshold: float | None = Form(None),
    loras: str | None = Form(None, description='JSON {"name": weight, ...} (or a list of names, weight 1.0); see /api/loras'),
    face: UploadFile | None = File(None, description="Optional picture of a face the people in the video should have. The FramePack model "
                                                     "gets it itself, next to the start image"),
    face_strength: float | None = Form(None, description=OPTIONS["face_strength"][3]),
    face_hold: bool | None = Form(None, description="Also give the model the face picture as a finished frame far away in time. Stronger, "
                                                    "but other parts of the picture can get into the video"),
    preset: str | None = Form(None, description="A saved preset of this generation type (see /presets); explicit fields override it"),
    save_metadata: bool = Form(True, description="Write the metadata JSON and start image next to the video"),
    remember: bool = Form(False, description="Keep these settings and inputs for GET /last-state"),
) -> dict:
    """The options shared by every generation endpoint. Only the fields a client sent are kept, so a
    preset can fill in the rest before the defaults do."""
    given = dict(locals())
    given["face"] = _image(face, "face")
    return {k: v for k, v in given.items() if v is not None}


def create_api(
    job_queue,
    submit_generation: Callable[..., str],
    settings,
    lora_names: list[str],
    toolbox=None,
    enhance_prompt: Callable[[str], str] | None = None,
    caption_image: Callable[[np.ndarray], str] | None = None,
    loaded_model: Callable[[], str | None] = lambda: None,
    loaded_models: Callable[[], list[str]] = list,
    unload_models: Callable[..., dict] | None = None,
    rescan_loras: Callable[[], None] | None = None,
) -> FastAPI:
    """Build the API app, which studio.py mounts at /api.

    ``submit_generation`` is studio.add_generation_job, ``job_queue`` the studio's VideoJobQueue and
    ``toolbox`` its post-processing VideoProcessor (post-processing endpoints are off without one).
    ``unload_models`` is studio.unload_models; ``rescan_loras`` updates ``lora_names`` from the LoRA folder.
    """
    app = FastAPI(title=APP_NAME, version=APP_VERSION, docs_url="/docs", redoc_url=None,
                  description="FramePack video generation (Original, F1, endframes, video extension and keyframe sequences), the queue, "
                              "and post-processing: upscaling, frame interpolation, filters, loops, joins and export.")
    tools = ToolWorker(toolbox) if toolbox is not None else None
    uploads = Path(settings.get("temp_dir") or paths.TEMP_DIR) / "api"
    outputs = Outputs(settings)
    presets_file = paths.SETTINGS_DIR / "generation_presets.json"
    app.state.tools = tools

    # ------------------------------------------------------------------ helpers

    def available_loras() -> list[str]:
        return [n for n in lora_names if n != DUMMY_LORA_NAME]

    def load_presets() -> dict:
        try:
            with open(presets_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def write_presets(data: dict) -> None:
        presets_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = presets_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, presets_file)

    async def remember(generation_type: str, given: dict, media: dict, **more) -> None:
        """Save a request for GET /last-state, if it asked for that."""
        if not given.get("remember"):
            return
        values = {k: v for k, v in (given | more).items() if k not in ("remember", "face")}
        if "face" in given:
            media = media | {"face_image": given["face"]}
        try:
            await asyncio.to_thread(last_state.save, values | {"model_type": generation_type}, media)
        except Exception as e:  # never fail a job over this
            print(f"Could not save the last state: {e}")

    async def save_upload(upload: UploadFile | None, name: str, required: bool = True) -> str | None:
        """Store an uploaded video with the temp files."""
        if upload is None or not upload.filename:
            if required:
                _bad(f"'{name}' (a video file) is required")
            return None
        uploads.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(upload.filename).stem)[:60] or "video"
        path = uploads / f"{stem}_{uuid.uuid4().hex[:8]}{Path(upload.filename).suffix.lower() or '.mp4'}"
        data = await upload.read()
        if not data:
            _bad(f"'{name}' is empty")
        path.write_bytes(data)
        return str(path)

    def source_video(job_id: str) -> str:
        """The video of a finished generation or post-processing job, or an earlier output, to process it further."""
        if job_id.startswith(PREFIX):
            path = outputs.path_of(job_id)
            if path is None:
                raise HTTPException(404, f"No such output: {job_id}")
            return str(path)
        job_id, _, index = job_id.partition("/")  # "<id>/1" is the second video of a job
        job = job_queue.get_job(job_id)
        if job is not None:
            if queue_status(job) != "done" or not job.result or not os.path.isfile(job.result):
                _bad(f"Job {job_id} has no finished video")
            return job.result
        tool_job = tools.get(job_id) if tools else None
        if tool_job is None:
            raise HTTPException(404, f"No such job: {job_id}")
        if tool_job.status != "done" or not tool_job.videos:
            _bad(f"Job {job_id} has no finished video")
        if index and not (index.isdigit() and int(index) < len(tool_job.videos)):
            raise HTTPException(404, f"Job {job_id} has no video {index}")
        return tool_job.videos[int(index or 0)]

    def resolve(model_type: str, given: dict) -> dict:
        """Merge explicit fields over the preset over the defaults, and validate."""
        values = {k: v[0] for k, v in OPTIONS.items()} | {
            "negative_prompt": "", "cache": "magcache", "latent_type": "noise", "combine_with_source": True, "loras": {}, "face_hold": False,
        }
        given = {k: v for k, v in given.items() if k != "remember"}
        preset_name = given.pop("preset", None)
        randomize = False
        if preset_name:
            preset = load_presets().get(model_type, {}).get(preset_name)
            if preset is None:
                _bad(f"No '{model_type}' preset named '{preset_name}' (see /api/presets)")
            for key, value in preset.items():
                if key in PRESET_KEYS and value is not None:
                    values[PRESET_KEYS[key]] = value
            randomize = bool(preset.get("randomize_seed"))
            values = _api_names(values)
        values |= given
        if randomize and "seed" not in given:
            values["seed"] = None

        if not (values.get("prompt") or "").strip():
            _bad("'prompt' is required (or a preset with one)")
        for name, (_, lo, hi, _) in OPTIONS.items():
            values[name] = _number(name, values[name], lo, hi, name in INT_OPTIONS)
        if values["cache"] not in CACHES:
            _bad(f"cache must be one of {', '.join(CACHES)}")
        if values["latent_type"] not in LATENT_TYPES:
            _bad(f"latent_type must be one of {', '.join(LATENT_TYPES)}")
        seed = values.get("seed")
        values["seed"] = random.randint(0, 2**31 - 1) if seed is None or int(seed) < 0 else int(seed)

        loras = values["loras"]
        if isinstance(loras, str):
            loras = _json(loras, "loras")
        if isinstance(loras, list):
            loras = {name: 1.0 for name in loras}
        if not isinstance(loras, dict):
            _bad("'loras' must be a JSON object of name: weight")
        unknown = [n for n in loras if n not in available_loras()]
        if unknown:
            _bad(f"Unknown LoRA(s): {', '.join(unknown)}. Available: {', '.join(available_loras()) or 'none'}")
        values["loras"] = {n: _number(f"LoRA weight for {n}", w, 0.0, 2.0, False) for n, w in loras.items()}
        return values

    def submit(model_type: str, values: dict, input_image=None, end_frame=None, video_path: str | None = None, **more):
        """Queue a generation job and return its ID (or its parameters, with only_params=True)."""
        weights = values["loras"]
        return submit_generation(
            model_type=model_type,
            input_image=video_path if video_path else input_image,
            end_frame_image=end_frame,
            end_frame_strength=values["end_frame_strength"],
            prompt_text=values["prompt"],
            n_prompt=values["negative_prompt"],
            seed=values["seed"],
            total_second_length=values["seconds"],
            latent_window_size=values["latent_window_size"],
            steps=values["steps"],
            cfg=values["cfg"],
            gs=values["distilled_cfg"],
            rs=values["cfg_rescale"],
            use_teacache=values["cache"] == "teacache",
            teacache_num_steps=values["teacache_steps"],
            teacache_rel_l1_thresh=values["teacache_threshold"],
            use_magcache=values["cache"] == "magcache",
            magcache_threshold=values["magcache_threshold"],
            magcache_max_consecutive_skips=values["magcache_max_skips"],
            magcache_retention_ratio=values["magcache_retention"],
            blend_sections=values["blend_sections"],
            latent_type=LATENT_TYPES[values["latent_type"]],
            clean_up_videos=settings.get("clean_up_videos", True),
            selected_loras=list(weights),
            resolutionW=values["width"],
            resolutionH=values["height"],
            input_image_path=video_path,
            combine_with_source=bool(values["combine_with_source"]),
            num_cleaned_frames=values["context_frames"],
            # The worker matches weights to names by position, over every LoRA the UI knows.
            lora_loaded_names=list(lora_names),
            lora_values=[weights.get(n, 1.0) for n in lora_names],
            save_metadata_checked=values.get("save_metadata", True),
            face_image=values.get("face"),
            face_strength=values["face_strength"],
            face_hold=bool(values["face_hold"]),
            **more,
        )

    def describe(job_id: str) -> dict:
        job = job_queue.get_job(job_id)
        if job is not None:
            return describe_queue_job(job, job_queue, settings)
        tool_job = tools.get(job_id) if tools else None
        if tool_job is None:
            raise HTTPException(404, "No such job")
        return tool_job.to_dict(tools.queue_position(tool_job))

    async def respond(job_ids: list[str], wait: bool, many: bool = False) -> JSONResponse:
        if wait:
            while not all(describe(j)["status"] in TERMINAL for j in job_ids):
                await asyncio.sleep(0.5)
        bodies = [describe(j) for j in job_ids]
        done = all(b["status"] in TERMINAL for b in bodies)
        return JSONResponse({"jobs": bodies} if many else bodies[0], status_code=200 if done else 202)

    def need_tools():
        if tools is None:
            raise HTTPException(503, "Post-processing is not available in this server")

    # ------------------------------------------------------------------ meta

    @app.get("/health")
    def health():
        jobs = job_queue.get_all_jobs()
        counts = {s: sum(queue_status(j) == s for j in jobs) for s in ("queued", "running")}
        return {"ok": True, "version": APP_VERSION, "loaded": loaded_models(), "offline": network.is_offline(), "queue": counts, "memory": memory_report()}

    @app.get("/options", summary="Choices, defaults and ranges for the operation fields")
    def options():
        upscale_models = {}
        if toolbox is not None:
            for key, m in toolbox.esrgan_upscaler.supported_models.items():
                upscale_models[key] = {"scale": m.get("scale"), "description": m.get("description", "")}
        return {
            "generate_models": list(GENERATE_MODELS), "extend_models": list(EXTEND_MODELS),
            "latent_types": list(LATENT_TYPES), "caches": list(CACHES),
            "plot": {"axes": {name: {"label": label, "kind": kind, "example": example} for name, (label, kind, example) in plot.AXES.items()},
                     "max_videos": plot.MAX_VIDEOS},
            "sequence": {"min_images": 2, "max_images": MAX_SEQUENCE_IMAGES},
            "randomize": {"min_images": 2, "max_images": MAX_POSES} | {
                k: {"default": v[0], "min": v[1], "max": v[2], "description": v[3]} for k, v in RANDOMIZE.items()},
            "options": {k: {"default": v[0], "min": v[1], "max": v[2], "description": v[3]} for k, v in OPTIONS.items()},
            "postprocess": {
                "operations": list(POSTPROCESS_OPS), "upscale_models": upscale_models, "tile_sizes": list(TILE_SIZES),
                "interpolation": list(INTERPOLATION), "loop_types": list(LOOP_TYPES),
                "export_formats": list(EXPORT_FORMATS),
                "filters": {k: {"default": v[0], "min": v[1], "max": v[2]} for k, v in FILTERS.items()},
                "filter_presets": filter_presets(),
            },
        }

    @app.post("/unload", summary="Free every loaded model and its VRAM, so another app can use the GPU")
    async def unload(wait: bool = Query(False, description="Wait for queued and running jobs to finish instead of answering 409")):
        if unload_models is None:
            raise HTTPException(503, "Unloading is not available in this server")
        tools_busy = lambda: tools is not None and any(j.status not in TERMINAL for j in tools.list())
        try:
            return await asyncio.to_thread(unload_models, wait, tools_busy)
        except BusyError as e:
            raise HTTPException(409, str(e))

    @app.get("/loras", summary="The LoRAs in the LoRA folder")
    def loras():
        if rescan_loras is not None:
            rescan_loras()
        return {"folder": settings.get("lora_dir"), "loras": available_loras()}

    @app.get("/presets", summary="The names of the saved generation presets, by generation type")
    def presets():
        return {model_type: sorted(entries) for model_type, entries in load_presets().items() if isinstance(entries, dict)}

    @app.get("/presets/{generation_type}/{name}", summary="A preset's options")
    def get_preset(generation_type: str, name: str):
        preset = load_presets().get(generation_type, {}).get(name)
        if preset is None:
            raise HTTPException(404, f"No '{generation_type}' preset named '{name}'")
        options = {PRESET_KEYS[k]: v for k, v in preset.items() if k in PRESET_KEYS and v is not None}
        if preset.get("randomize_seed"):
            options.pop("seed", None)
        return _api_names(options)

    @app.put("/presets/{generation_type}/{name}", summary="Save a preset: the options to fill in for this generation type")
    def put_preset(generation_type: str, name: str, options: dict = Body(..., examples=[{"steps": 25, "cache": "magcache", "loras": {}}])):
        if generation_type not in PRESET_TYPES:
            _bad(f"The generation type must be one of {', '.join(PRESET_TYPES)}")
        unknown = [k for k in options if k not in PRESET_NAMES]
        if unknown:
            _bad(f"Unknown option(s): {', '.join(unknown)}. Available: {', '.join(PRESET_NAMES)}")
        data = load_presets()
        data.setdefault(generation_type, {})[name] = {PRESET_NAMES[k]: v for k, v in options.items()} | {"randomize_seed": options.get("seed") is None}
        write_presets(data)
        return options

    @app.delete("/presets/{generation_type}/{name}", status_code=204, summary="Delete a preset")
    def delete_preset(generation_type: str, name: str):
        data = load_presets()
        if data.get(generation_type, {}).pop(name, None) is None:
            raise HTTPException(404, f"No '{generation_type}' preset named '{name}'")
        write_presets(data)

    @app.get("/settings", summary="Settings that apply to every job")
    def get_settings():
        def value(name):
            stored = settings.get(name)
            # FramePack Studio wrote "None" for no choice.
            return "" if name.startswith("startup_") and stored in (None, "None") else stored

        return {name: {"value": value(name), "default": settings.default_settings.get(name), "min": lo, "max": hi,
                       "choices": list(kind) if isinstance(kind, tuple) else None, "description": description}
                for name, (kind, lo, hi, description) in SETTINGS.items()}

    @app.put("/settings", summary="Change settings")
    def put_settings(values: dict = Body(..., examples=[{"mp4_crf": 16}])):
        for name, value in values.items():
            if name not in SETTINGS:
                _bad(f"Unknown setting '{name}'. Available: {', '.join(SETTINGS)}")
            kind, lo, hi, _ = SETTINGS[name]
            if kind in (int, float):
                values[name] = _number(name, value, lo, hi, kind is int)
            elif isinstance(kind, tuple):
                if value not in kind:
                    _bad(f"{name} must be one of {', '.join(repr(k) for k in kind)}")
            elif not isinstance(value, kind):
                _bad(f"{name} must be a {'boolean' if kind is bool else 'string'}")
        settings.save_settings(**values)
        if toolbox is not None and "toolbox_autosave_enabled" in values:
            toolbox.set_autosave_mode(values["toolbox_autosave_enabled"], silent=True)
        return get_settings()

    @app.post("/cleanup", summary="Delete the temporary files: uploads, and processed videos that were not saved")
    def cleanup():
        need_tools()
        # Waiting jobs may still need them.
        if any(j.status not in TERMINAL for j in tools.list()) or any(queue_status(j) not in TERMINAL for j in job_queue.get_all_jobs()):
            raise HTTPException(409, "Some jobs are not finished yet, and may need the temporary files")
        return {"report": toolbox.tb_clear_temporary_files()}

    @app.get("/size", summary="The size a video will have: the closest supported one")
    def size(width: int = Query(640, ge=1, le=4096), height: int = Query(640, ge=1, le=4096),
             image_width: int | None = Query(None, ge=1, description="With a start image: its size; the video takes its shape"),
             image_height: int | None = Query(None, ge=1)):
        if image_width and image_height:
            h, w = find_nearest_bucket(image_height, image_width, resolution=width)
        else:
            h, w = find_nearest_bucket(height, width, (width + height) / 2)
        return {"width": w, "height": h}

    @app.post("/metadata", summary="Read the settings of a video from its JSON file, or from the start image (PNG) next to it")
    async def metadata(file: UploadFile = File(...)):
        try:
            return from_metadata(read_metadata(await file.read()))
        except (ValueError, OSError) as e:
            _bad(str(e))

    @app.get("/models", summary="The model checkpoints and whether they are downloaded")
    async def models():
        def downloaded(repo: str) -> bool:
            snapshots = paths.HF_HOME / "hub" / f"models--{repo.replace('/', '--')}" / "snapshots"
            return snapshots.is_dir() and any(snapshots.iterdir())

        rows = []
        for name, (repo, used_by) in MODEL_REPOS.items():
            rows.append({"name": name, "repo": repo, "used_by": used_by,
                         "downloaded": await asyncio.to_thread(downloaded, repo)})
        return {"loaded": loaded_model(), "cache": str(paths.HF_HOME), "models": rows}

    # ------------------------------------------------------------------ generation

    @app.post("/generate", status_code=202, summary="Image-to-video (or text-to-video) with Original or F1")
    async def generate(
        model: str = Form("original", description="original or f1"),
        image: UploadFile | None = File(None, description="Start frame; without one the video starts from latent_type"),
        image_from_job: str | None = Form(None, description="Or: start from the last frame of a finished job's video (or an output's, see /outputs)"),
        end_frame: UploadFile | None = File(None, description="Optional end frame (original only: 'Original with Endframe')"),
        end_frame_strength: float | None = Form(None, description=OPTIONS["end_frame_strength"][3]),
        latent_type: str | None = Form(None, description="Start without an image from: noise, white, black or green"),
        count: int = Form(1, ge=1, le=100, description="How many videos to queue (seed, seed+1, ...); more than 1 returns {\"jobs\": [...]}"),
        random_seeds: bool = Form(False, description="With count > 1: a new random seed per video instead of seed+1"),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        model = model.lower()
        if model not in GENERATE_MODELS:
            _bad(f"model must be one of {', '.join(GENERATE_MODELS)}")
        img, end = _image(image, "image"), _image(end_frame, "end_frame")
        if img is None and image_from_job:
            try:
                img = await asyncio.to_thread(extract_last_frame, source_video(image_from_job))
            except ValueError as e:
                _bad(f"Could not take the last frame of job {image_from_job}: {e}")
        if end is not None and model != "original":
            _bad("end_frame needs model=original")
        model_type = "Original with Endframe" if end is not None else GENERATE_MODELS[model]
        given = opts | {k: v for k, v in (("end_frame_strength", end_frame_strength), ("latent_type", latent_type)) if v is not None}
        values = resolve(model_type, given)
        await remember(model_type, given, {"input_image": img, "end_frame_image": end}, model=model, count=count, random_seeds=random_seeds)
        job_ids = []
        for i in range(count):
            seed = random.randint(0, 2**31 - 1) if random_seeds and i else values["seed"] + (0 if random_seeds else i)
            job_ids.append(await asyncio.to_thread(submit, model_type, values | {"seed": seed}, img, end))
        return await respond(job_ids, wait, many=count > 1)

    @app.post("/extend", status_code=202, summary="Extend a video (Video / Video F1), optionally towards an end frame")
    async def extend(
        video: UploadFile | None = File(None, description="The video to continue"),
        source_job: str | None = Form(None, description="Or: continue the video of a finished job (or an output, see /outputs)"),
        model: str = Form("original", description="original (Video) or f1 (Video F1)"),
        end_frame: UploadFile | None = File(None, description="Optional end frame (original only: 'Video with Endframe')"),
        end_frame_strength: float | None = Form(None),
        combine_with_source: bool | None = Form(None, description="Join the result onto the source video (default true)"),
        context_frames: int | None = Form(None, description=OPTIONS["context_frames"][3]),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        model = model.lower()
        if model not in EXTEND_MODELS:
            _bad(f"model must be one of {', '.join(EXTEND_MODELS)}")
        end = _image(end_frame, "end_frame")
        if end is not None and model != "original":
            _bad("end_frame needs model=original")
        model_type = EXTEND_MODELS[model]
        given = opts | {k: v for k, v in (("end_frame_strength", end_frame_strength),
                                          ("combine_with_source", combine_with_source),
                                          ("context_frames", context_frames)) if v is not None}
        # Presets are saved per UI type, and the UI calls the endframe variant its own type.
        values = resolve("Video with Endframe" if end is not None else model_type, given)
        path = source_video(source_job) if source_job and not (video and video.filename) else await save_upload(video, "video")
        await remember("Video with Endframe" if end is not None else model_type, given, {"input_video": path, "end_frame_image": end}, model=model)
        job_id = await asyncio.to_thread(submit, model_type, values, None, end, path)
        return await respond([job_id], wait)

    @app.post("/batch", status_code=202, summary="One image-to-video job per image, with the same settings")
    async def batch(
        images: list[UploadFile] = File(..., description="Start frames, one job each"),
        model: str = Form("original", description="original or f1"),
        random_seeds: bool = Form(False, description="A new random seed per image (default: seed, seed+1, ...)"),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        model = model.lower()
        if model not in GENERATE_MODELS:
            _bad(f"model must be one of {', '.join(GENERATE_MODELS)}")
        frames = [_read_image(u, "images") for u in images if u.filename]
        if not frames:
            _bad("'images' needs at least one image")
        model_type = GENERATE_MODELS[model]
        values = resolve(model_type, opts)
        await remember(model_type, opts, {f"batch_image_{i}": f for i, f in enumerate(frames, 1)},
                       model=model, batch=True, random_seeds=random_seeds)
        job_ids = []
        for i, img in enumerate(frames):
            seed = random.randint(0, 2**31 - 1) if random_seeds and i else values["seed"] + (0 if random_seeds else i)
            job_ids.append(await asyncio.to_thread(submit, model_type, values | {"seed": seed}, img))
        return await respond(job_ids, wait, many=True)

    @app.post("/sequence", status_code=202, summary="One video through two or more keyframes, a generated segment between each pair")
    async def sequence(
        images: list[UploadFile] = File(..., description=f"Keyframes in order, 2 to {MAX_SEQUENCE_IMAGES}"),
        prompts: str | None = Form(None, description="JSON list, one prompt per segment (one fewer than images); "
                                                     "blank entries use 'prompt'"),
        segment_seconds: str | None = Form(None, description="JSON list, one length per segment; without it every segment is 'seconds' long"),
        chain: bool = Form(True, description="Start each segment from the last frame the one before produced, so the joins "
                                             "have no jump; false starts each segment exactly on its keyframe"),
        end_frame_strength: float | None = Form(None, description="How strongly each next keyframe guides its segment"),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        frames = [_read_image(u, "images") for u in images if u.filename]
        if not 2 <= len(frames) <= MAX_SEQUENCE_IMAGES:
            _bad(f"'images' needs 2 to {MAX_SEQUENCE_IMAGES} keyframes")
        count = len(frames) - 1
        segment_prompts = _json(prompts, "prompts")
        if segment_prompts is not None and (not isinstance(segment_prompts, list) or len(segment_prompts) != count
                                            or not all(isinstance(p, (str, type(None))) for p in segment_prompts)):
            _bad(f"'prompts' must be a JSON list of {count} strings (one per segment)")
        lengths = _json(segment_seconds, "segment_seconds")
        if lengths is not None:
            if not isinstance(lengths, list) or len(lengths) != count:
                _bad(f"'segment_seconds' must be a JSON list of {count} numbers (one per segment)")
            lo, hi = OPTIONS["seconds"][1:3]
            lengths = [_number("segment_seconds", s, lo, hi, False) for s in lengths]
        given = opts | ({"end_frame_strength": end_frame_strength} if end_frame_strength is not None else {})
        # 'prompt' only fills in blank segment prompts, so it isn't needed when every segment has one.
        if segment_prompts and all((p or "").strip() for p in segment_prompts) and not (given.get("prompt") or "").strip():
            given["prompt"] = segment_prompts[0]
        values = resolve("Sequence", given)
        await remember("Sequence", given, {f"sequence_image_{i}": f for i, f in enumerate(frames, 1)},
                       prompts=segment_prompts, segment_seconds=lengths, chain=chain)
        job_id = await asyncio.to_thread(submit, "Sequence", values, frames[0], sequence_images=frames,
                                         sequence_prompts=segment_prompts, sequence_seconds=lengths, chain_segments=chain)
        return await respond([job_id], wait)

    @app.post("/randomize", status_code=202, summary="One long video that wanders between poses, in a random order with parts of random lengths")
    async def randomize(
        images: list[UploadFile] = File(..., description=f"The poses, 2 to {MAX_POSES}, of the same character in the same place. Each can come up many times"),
        prompts: str | None = Form(None, description="JSON list, one text per image: what happens on the way to that pose. It is added to 'prompt'"),
        total_seconds: float | None = Form(None, description=RANDOMIZE["total_seconds"][3]),
        min_seconds: float | None = Form(None, description=RANDOMIZE["min_seconds"][3]),
        max_seconds: float | None = Form(None, description=RANDOMIZE["max_seconds"][3]),
        stay: float | None = Form(None, description=RANDOMIZE["stay"][3]),
        free: float | None = Form(None, description=RANDOMIZE["free"][3]),
        loop: bool = Form(False, description="End in the pose it starts with, so that the video can be repeated"),
        end_frame_strength: float | None = Form(None, description="How strongly each pose guides the part that goes to it"),
        count: int = Form(1, ge=1, le=20, description="How many videos to queue, each with another order (seed, seed+1, ...); more than 1 returns {\"jobs\": [...]}"),
        random_seeds: bool = Form(False, description="With count > 1: a new random seed per video instead of seed+1"),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        poses = [_read_image(u, "images") for u in images if u.filename]
        if not 2 <= len(poses) <= MAX_POSES:
            _bad(f"'images' needs 2 to {MAX_POSES} poses")
        texts = _json(prompts, "prompts") or [""] * len(poses)
        if not isinstance(texts, list) or len(texts) != len(poses) or not all(isinstance(t, (str, type(None))) for t in texts):
            _bad(f"'prompts' must be a JSON list of {len(poses)} strings (one per image)")
        sent = {"total_seconds": total_seconds, "min_seconds": min_seconds, "max_seconds": max_seconds, "stay": stay, "free": free}
        chosen = {k: _number(k, v if sent[k] is None else sent[k], lo, hi, False) for k, (v, lo, hi, _) in RANDOMIZE.items()}
        if chosen["min_seconds"] > chosen["max_seconds"]:
            _bad("min_seconds can't be more than max_seconds")
        if chosen["stay"] + chosen["free"] > 1:
            _bad("stay and free can't be more than 1 together")
        given = opts | ({"end_frame_strength": end_frame_strength} if end_frame_strength is not None else {})
        values = resolve("Sequence", given)
        how = chosen | {"loop": loop, "prompts": [(t or "").strip() for t in texts]}
        await remember("Sequence", given, {f"sequence_image_{i}": f for i, f in enumerate(poses, 1)},
                       randomize=how, count=count, random_seeds=random_seeds)

        def add(seed: int) -> str:
            order, lengths = draw(len(poses), chosen["total_seconds"], chosen["min_seconds"], chosen["max_seconds"], seed,
                                  chosen["stay"], chosen["free"], loop)
            ways = ["" if to is None or not how["prompts"][to] else f"{values['prompt'].strip()} {how['prompts'][to]}" for to in order[1:]]
            return submit("Sequence", values | {"seed": seed}, poses[order[0]], sequence_images=poses, sequence_order=order,
                          sequence_prompts=ways, sequence_seconds=lengths, randomize=how)

        job_ids = []
        for i in range(count):
            seed = random.randint(0, 2**31 - 1) if random_seeds and i else values["seed"] + (0 if random_seeds else i)
            job_ids.append(await asyncio.to_thread(add, seed))
        return await respond(job_ids, wait, many=count > 1)

    @app.post("/plot", status_code=202, summary="The same video with one to three options changed step by step, put side by side in one video")
    async def make_plot(
        x: str = Form(..., description='The columns, as JSON: {"axis": "steps", "values": [15, 20, 25]}. For "values", "15-30 [3]" means 3 '
                                       'numbers from 15 to 30, and "a, b" is a list. The axes are in /options; prompt_add appends each value to '
                                       "the prompt, and prompt_replace puts each value in the place of the first one"),
        y: str | None = Form(None, description="The rows, like x"),
        z: str | None = Form(None, description="Blocks of rows below each other, like x; needs y"),
        model: str = Form("original", description="original or f1"),
        image: UploadFile | None = File(None, description="Start frame; without one the videos start from latent_type"),
        end_frame: UploadFile | None = File(None, description="Optional end frame, for the videos made with original"),
        end_frame_strength: float | None = Form(None), latent_type: str | None = Form(None),
        wait: bool = Form(False), opts: dict = Depends(generation_options),
    ):
        model = model.lower()
        if model not in GENERATE_MODELS:
            _bad(f"model must be one of {', '.join(GENERATE_MODELS)}")
        img, end = _image(image, "image"), _image(end_frame, "end_frame")
        given = opts | {k: v for k, v in (("end_frame_strength", end_frame_strength), ("latent_type", latent_type)) if v is not None}
        type_of = lambda m: "Original with Endframe" if end is not None and m == "original" else GENERATE_MODELS[m]
        base = resolve(type_of(model), given)
        if z and not y:
            _bad("z needs y")
        choices = {"model": list(GENERATE_MODELS), "latent_type": list(LATENT_TYPES), "cache": list(CACHES)}
        limits = {k: (v[1], v[2]) for k, v in OPTIONS.items()}
        try:
            axes = [plot.read_axis(name, _json(text, name), choices, limits, INT_OPTIONS | {"seed"})
                    for name, text in (("x", x), ("y", y), ("z", z)) if text]
            plot.check(axes, base["prompt"])
        except ValueError as e:
            _bad(str(e))
        names = {a["axis"] for a in axes}
        models_used = next((a["values"] for a in axes if a["axis"] == "model"), [model])
        if end is not None and "original" not in models_used:
            _bad("end_frame needs model=original")
        if "end_frame_strength" in names and end is None:
            _bad("The axis end_frame_strength needs an end_frame")
        if "face_strength" in names and "face" not in opts:
            _bad("The axis face_strength needs a face")
        if "latent_type" in names and img is not None:
            _bad("The axis latent_type is about videos without an image")
        await remember(type_of(model), given, {"input_image": img, "end_frame_image": end}, model=model, plot={
            name: axis for name, axis in zip("xyz", axes)})

        def add() -> str:
            starts, videos = {}, []
            for place, changes in plot.cells(axes, base["prompt"]):
                values = base | changes
                made_with = values.pop("model", model)
                params = submit(type_of(made_with), values, img, end if made_with == "original" else None, only_params=True)
                if img is None:  # the same noise for all of them
                    params["input_image"] = starts.setdefault(values["latent_type"], params["input_image"])
                videos.append(params | {"plot": axes, "plot_cell": list(place)})
            shared = {k: v for k, v in videos[0].items() if k != "plot_cell"} | {
                "model_type": type_of(model), "prompt_text": base["prompt"], "seed": base["seed"], "input_image": None,
                "end_frame_image": None, "face_image": None}
            return job_queue.add_job(shared, job_type=JobType.GRID, child_job_params_list=videos)

        return await respond([await asyncio.to_thread(add)], wait)

    # ------------------------------------------------------------------ prompt helpers

    @app.post("/enhance", summary="Rewrite a prompt with more visual detail (a small local LLM)")
    async def enhance(prompt: str = Form(...)):
        if enhance_prompt is None:
            raise HTTPException(503, "The prompt enhancer is not available in this server")
        try:
            return {"prompt": await asyncio.to_thread(enhance_prompt, prompt)}
        except RuntimeError as e:  # e.g. the model is not downloaded and the app is offline
            raise HTTPException(503, str(e))

    @app.post("/caption", summary="Describe an image as a prompt (a small local vision model)")
    async def caption(image: UploadFile = File(...)):
        if caption_image is None:
            raise HTTPException(503, "The captioner is not available in this server")
        frame = _read_image(image, "image")
        try:
            return {"prompt": await asyncio.to_thread(caption_image, frame)}
        except RuntimeError as e:  # e.g. the model is not downloaded and the app is offline
            raise HTTPException(503, str(e))

    # ------------------------------------------------------------------ post-processing

    def op_upscale(p: dict) -> dict:
        models_ = toolbox.esrgan_upscaler.supported_models
        key = p.get("model") or next(iter(models_))
        if key not in models_:
            _bad(f"upscale model must be one of {', '.join(models_)}")
        tile = _number("tile", p.get("tile", 0), 0, 512, True)
        if tile not in TILE_SIZES:
            _bad(f"tile must be one of {', '.join(map(str, TILE_SIZES))}")
        native = float(models_[key].get("scale") or 4)
        return {"model_key": key,
                "output_scale_factor_ui": _number("scale", p.get("scale", native), 1.0, native, False),
                "tile_size": tile, "enhance_face": bool(p.get("enhance_face", False)),
                "denoise_strength_ui": _number("denoise", p.get("denoise", 0.5), 0.0, 1.0, False),
                "use_streaming": bool(p.get("streaming", False))}

    def op_interpolate(p: dict) -> dict:
        mode = str(p.get("interpolation", "none")).lower()
        if mode not in INTERPOLATION:
            _bad(f"interpolation must be one of {', '.join(INTERPOLATION)}")
        return {"target_fps_mode": INTERPOLATION[mode], "speed_factor": _number("speed", p.get("speed", 1.0), 0.25, 4.0, False),
                "use_streaming": bool(p.get("streaming", False))}

    def op_filters(p: dict) -> dict:
        unknown = [k for k in p if k not in FILTERS]
        if unknown:
            _bad(f"Unknown filter(s): {', '.join(unknown)}")
        return {k: _number(k, p.get(k, d), lo, hi, False) for k, (d, lo, hi) in FILTERS.items()}

    def op_loop(p: dict) -> dict:
        kind = p.get("type", "loop")
        if kind not in LOOP_TYPES:
            _bad(f"loop type must be one of {', '.join(LOOP_TYPES)}")
        return {"loop_type": kind, "num_loops": _number("loops", p.get("loops", 1), 1, 10, True)}

    def op_export(p: dict) -> dict:
        fmt = str(p.get("format", "mp4")).lower()
        if fmt not in EXPORT_FORMATS:
            _bad(f"format must be one of {', '.join(EXPORT_FORMATS)}")
        name = p.get("name") or None
        return {"export_format": EXPORT_FORMATS[fmt], "quality_slider": _number("quality", p.get("quality", 85), 0, 100, True),
                "max_width": _number("max_width", p.get("max_width", 1024), 256, 2048, True),
                "output_base_name_override": re.sub(r"[^A-Za-z0-9_-]+", "_", name) if name else None}

    # API op name -> (toolbox pipeline op name, parameter builder)
    OPS = {"upscale": ("upscale", op_upscale), "interpolate": ("frame_adjust", op_interpolate),
           "filters": ("filters", op_filters), "loop": ("loop", op_loop), "export": ("export", op_export)}

    def pipeline(operations) -> list[dict]:
        if not isinstance(operations, list) or not operations:
            _bad("'operations' must be a non-empty JSON list")
        steps = []
        for i, op in enumerate(operations):
            if not isinstance(op, dict) or op.get("op") not in OPS:
                _bad(f"operations[{i}] needs \"op\": one of {', '.join(OPS)}")
            name, build = OPS[op["op"]]
            steps.append({"name": name, "params": build({k: v for k, v in op.items() if k != "op"})})
        return steps

    def result_of(outs: list) -> ToolResult:
        """The videos an operation made. ``temporary``: they are not kept (see toolbox_autosave_enabled)."""
        videos = [str(o) for o in outs if o and os.path.isfile(o)]
        temp = getattr(toolbox, "temp_dir", None)
        temporary = bool(temp) and any(Path(v).resolve().is_relative_to(Path(temp).resolve()) for v in videos)
        return ToolResult(videos, {"temporary": True} if temporary else {})

    async def run_pipeline(kind: str, steps: list[dict], video: UploadFile | None, source_job: str | None, wait: bool, params: dict):
        need_tools()
        path = source_video(source_job) if source_job and not (video and video.filename) else await save_upload(video, "video")
        return await process_files(kind, steps, [path], wait, params)

    async def process_files(kind: str, steps: list[dict], files: list[str], wait: bool, params: dict):
        def run(progress):
            outs, failed = [], []
            for i, path in enumerate(files):
                part = PartOf(progress, i, len(files)) if len(files) > 1 else progress
                part(0, desc="Starting")  # also stops here after a cancel
                outs.append(toolbox.tb_process_video_batch([path], {"operations": steps}, progress=part))
                if not outs[-1]:
                    failed.append(os.path.basename(path))
            result = result_of(outs)
            if result.videos and failed:
                result.info["failed"] = failed
            return result

        job = tools.submit(kind, params | {"source": ", ".join(os.path.basename(f) for f in files)}, run)
        return await respond([job.id], wait)

    async def sources(videos: list[UploadFile], source_jobs: str | None) -> list[str]:
        """The videos of a request that takes several: the uploads, then those of the jobs."""
        job_list = _json(source_jobs, "source_jobs") or []
        if not isinstance(job_list, list) or not all(isinstance(j, str) for j in job_list):
            _bad("'source_jobs' must be a JSON list of IDs")
        found = [source_video(j) for j in job_list]
        return [await save_upload(v, "videos") for v in videos if v.filename] + found

    @app.post("/postprocess", status_code=202, summary="Run a chain of post-processing operations on one or more videos")
    async def postprocess(
        operations: str = Form(..., description='JSON list, e.g. [{"op": "upscale", "model": "RealESRGAN_x2plus"}, {"op": "export", "format": "gif"}]'),
        video: UploadFile | None = File(None),
        source_job: str | None = Form(None, description="Or: the video of a finished job (or an output, see /outputs)"),
        videos: list[UploadFile] = File(default=[], description="Several videos, which all go through the same operations"),
        source_jobs: str | None = Form(None, description="Or/also: a JSON list of job or output IDs"),
        wait: bool = Form(False),
    ):
        need_tools()
        ops = _json(operations, "operations")
        steps = pipeline(ops)
        several = await sources(videos, source_jobs)
        if not several:
            return await run_pipeline("postprocess", steps, video, source_job, wait, {"operations": ops})
        if (video and video.filename) or source_job:
            _bad("Send 'video' or 'source_job', or several with 'videos' and 'source_jobs'")
        return await process_files("postprocess", steps, several, wait, {"operations": ops})

    # Chains of operations to use again, and the settings of the filters.

    @app.get("/workflows", summary="The saved chains of operations, by name")
    def workflows():
        return toolbox_presets.workflows()

    @app.put("/workflows/{name}", summary="Save a chain of operations, as /postprocess takes it")
    def put_workflow(name: str, operations: list[dict] = Body(..., examples=[[{"op": "upscale", "model": "RealESRGAN_x2plus"}]])):
        need_tools()
        pipeline(operations)
        if name == "None":
            _bad("Choose another name")
        toolbox_presets.workflow_file.write(toolbox_presets.workflow_file.read() | {name: {"operations": operations}})
        return operations

    @app.get("/filter-presets", summary="The saved settings of the filters, by name")
    def get_filter_presets():
        return filter_presets()

    @app.put("/filter-presets/{name}", summary="Save settings of the filters, as /filters takes them")
    def put_filter_preset(name: str, values: dict = Body(..., examples=[{"contrast": 1.2}])):
        if name == "none":
            _bad("'none' can't be changed")
        op_filters(values)
        toolbox_presets.filter_file.write(toolbox_presets.filter_file.read() | {name: values})
        return values

    def delete_from(file, name: str, protected: str):
        data = file.read()
        if name == protected or data.pop(name, None) is None:
            raise HTTPException(404, f"No preset named '{name}'")
        file.write(data)

    @app.delete("/workflows/{name}", status_code=204, summary="Delete a saved chain of operations")
    def delete_workflow(name: str):
        delete_from(toolbox_presets.workflow_file, name, "None")

    @app.delete("/filter-presets/{name}", status_code=204, summary="Delete saved settings of the filters")
    def delete_filter_preset(name: str):
        delete_from(toolbox_presets.filter_file, name, "none")

    @app.post("/upscale", status_code=202, summary="Upscale a video with Real-ESRGAN, optionally restoring faces (GFPGAN)")
    async def upscale(
        video: UploadFile | None = File(None), source_job: str | None = Form(None),
        model: str | None = Form(None, description="See /api/options; default the first model"),
        scale: float | None = Form(None, description="Output scale, up to the model's native scale"),
        tile: int = Form(0, description="0 (no tiling), 256 or 512; tiles use less VRAM"),
        enhance_face: bool = Form(False), denoise: float = Form(0.5, description="RealESR-general-x4v3 only, 0-1"),
        streaming: bool = Form(False, description="Low-memory mode for long or large videos"),
        wait: bool = Form(False),
    ):
        need_tools()
        p = {k: v for k, v in dict(model=model, scale=scale, tile=tile, enhance_face=enhance_face, denoise=denoise,
                                   streaming=streaming).items() if v is not None}
        return await run_pipeline("upscale", [{"name": "upscale", "params": op_upscale(p)}], video, source_job, wait, p)

    @app.post("/interpolate", status_code=202, summary="RIFE frame interpolation and speed change")
    async def interpolate(
        video: UploadFile | None = File(None), source_job: str | None = Form(None),
        interpolation: str = Form("2x", description="none, 2x or 4x frames"),
        speed: float = Form(1.0, description="0.25-4; below 1 slows the video down (ignored when streaming)"),
        streaming: bool = Form(False), wait: bool = Form(False),
    ):
        need_tools()
        p = {"interpolation": interpolation, "speed": speed, "streaming": streaming}
        return await run_pipeline("interpolate", [{"name": "frame_adjust", "params": op_interpolate(p)}], video, source_job, wait, p)

    @app.post("/filters", status_code=202, summary="Colour and detail filters (FFmpeg)")
    async def filters(
        video: UploadFile | None = File(None), source_job: str | None = Form(None),
        values: str = Form(..., description='JSON, e.g. {"brightness": 10, "saturation": 1.2, "vignette": 30}; see /api/options'),
        wait: bool = Form(False),
    ):
        need_tools()
        p = _json(values, "values")
        if not isinstance(p, dict):
            _bad("'values' must be a JSON object")
        return await run_pipeline("filters", [{"name": "filters", "params": op_filters(p)}], video, source_job, wait, p)

    @app.post("/loop", status_code=202, summary="Repeat a video, as a loop or ping-pong")
    async def loop(
        video: UploadFile | None = File(None), source_job: str | None = Form(None),
        type: str = Form("loop", description="loop or ping-pong"), loops: int = Form(1, description="Extra repeats, 1-10"),
        wait: bool = Form(False),
    ):
        need_tools()
        p = {"type": type, "loops": loops}
        return await run_pipeline("loop", [{"name": "loop", "params": op_loop(p)}], video, source_job, wait, p)

    @app.post("/export", status_code=202, summary="Convert to MP4, WebM or GIF, with a quality and a maximum width")
    async def export(
        video: UploadFile | None = File(None), source_job: str | None = Form(None),
        format: str = Form("mp4", description="mp4, webm or gif"), quality: int = Form(85, description="0-100"),
        max_width: int = Form(1024, description="256-2048; keeps the aspect ratio"),
        name: str | None = Form(None, description="Output file name (optional)"),
        wait: bool = Form(False),
    ):
        need_tools()
        p = {k: v for k, v in dict(format=format, quality=quality, max_width=max_width, name=name).items() if v is not None}
        return await run_pipeline("export", [{"name": "export", "params": op_export(p)}], video, source_job, wait, p)

    @app.post("/join", status_code=202, summary="Join two or more videos end to end")
    async def join(
        videos: list[UploadFile] = File(default=[], description="Videos in order"),
        source_jobs: str | None = Form(None, description="Or/also: JSON list of job or output IDs whose videos to append"),
        name: str | None = Form(None), wait: bool = Form(False),
    ):
        need_tools()
        files = await sources(videos, source_jobs)
        if len(files) < 2:
            _bad("Joining needs at least two videos")
        base = re.sub(r"[^A-Za-z0-9_-]+", "_", name) if name else None

        def run(progress):
            return result_of([toolbox.tb_join_videos(files, base, progress=progress)])

        job = tools.submit("join", {"videos": [os.path.basename(f) for f in files], "name": base}, run)
        return await respond([job.id], wait)

    @app.post("/analyze", summary="Report a video's format, size, frame rate, length and audio")
    async def analyze(video: UploadFile = File(...)):
        need_tools()
        path = await save_upload(video, "video")
        report = await asyncio.to_thread(toolbox.tb_analyze_video_input, path)
        return {"report": report}

    # ------------------------------------------------------------------ files

    unfinished = lambda: {output_id(j) for j in job_queue.get_all_jobs() if queue_status(j) not in TERMINAL}
    add_file_routes(app, outputs, unfinished, from_metadata, toolbox, tools, save_upload, source_video, respond)

    # ------------------------------------------------------------------ last state

    @app.get("/last-state", summary="The settings and inputs of the last generation sent with remember=true")
    def get_last_state():
        state = last_state.load()
        if state is None:
            raise HTTPException(404, "No saved state yet: send a generation with remember=true")
        values = dict(state["values"])
        return {
            "saved": state["saved"],
            "generation_type": values.pop("model_type", None),
            "settings": values,
            "files": {name: f"{API_BASE_URL}/last-state/files/{name}" if f else None for name, f in state["media"].items()},
        }

    @app.get("/last-state/files/{name}", summary="An input of the last state: 'input_image', 'input_video', 'end_frame_image', 'face_image', 'sequence_image_N' or 'batch_image_N'")
    def get_last_state_file(name: str, download: bool = False):
        state = last_state.load()
        path = last_state.media_path(state, name) if state else None
        if not path:
            raise HTTPException(404, "No such file")
        ext = os.path.splitext(path)[1].lower()
        return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
                            filename=f"{name}{ext}" if download else None)

    # ------------------------------------------------------------------ jobs

    @app.get("/jobs", summary="Generation and post-processing jobs, newest first")
    def list_jobs(limit: int = 50):
        rows = [describe_queue_job(j, job_queue, settings) for j in job_queue.get_all_jobs()]
        if tools:
            rows += [j.to_dict(tools.queue_position(j)) for j in tools.list()]
        return sorted(rows, key=lambda r: r["created"] or 0, reverse=True)[:limit]

    @app.delete("/jobs", summary="Cancel every queued job (running jobs keep going)")
    def cancel_queued():
        cancelled = job_queue.clear_queue()
        if tools:
            cancelled += tools.cancel_queued()
        return {"cancelled": cancelled}

    @app.delete("/jobs/finished", summary="Take the finished jobs out of the list. Their files stay")
    def clear_finished():
        return {"removed": job_queue.clear_finished() + (tools.clear_finished() if tools else 0)}

    @app.get("/queue/saved", summary="How many videos were still waiting when the app stopped")
    def saved_queue():
        return {"waiting": job_queue.saved_count()}

    @app.post("/queue/resume", summary="Queue the videos that were still waiting when the app stopped")
    def resume_queue():
        return job_queue.resume()

    @app.delete("/queue/saved", summary="Forget the videos that were still waiting when the app stopped")
    def discard_queue():
        return {"discarded": job_queue.discard_saved()}

    @app.get("/queue/export", summary="The waiting and running generation jobs with their images, as a zip file for /queue/import")
    async def export_queue():
        uploads.mkdir(parents=True, exist_ok=True)
        path = uploads / f"queue_{uuid.uuid4().hex[:8]}.zip"
        if not await asyncio.to_thread(job_queue.export_zip, path):
            path.unlink(missing_ok=True)
            raise HTTPException(404, "No videos are waiting")
        return FileResponse(path, media_type="application/zip", filename="queue_export.zip", background=BackgroundTask(path.unlink, missing_ok=True))

    @app.post("/queue/import", summary="Queue the jobs of an exported zip file, or of a queue.json")
    async def import_queue(file: UploadFile = File(...)):
        uploads.mkdir(parents=True, exist_ok=True)
        path = uploads / f"queue_{uuid.uuid4().hex[:8]}"
        path.write_bytes(await file.read())
        try:
            return await asyncio.to_thread(job_queue.import_file, path)
        except (ValueError, OSError, BadZipFile) as e:
            _bad(f"Could not read this queue: {e}")
        finally:
            path.unlink(missing_ok=True)

    @app.get("/jobs/{job_id}")
    async def get_job(job_id: str, wait: bool = False):
        describe(job_id)  # 404 before waiting
        return await respond([job_id], wait)

    @app.post("/jobs/{job_id}/save", summary="Keep the videos of a post-processing job that were only temporary")
    def save_job(job_id: str):
        job = tools.get(job_id) if tools else None
        if job is None:
            raise HTTPException(404, "No such post-processing job")
        if job.info.get("temporary"):
            job.videos = [str(toolbox.tb_copy_video_to_permanent_storage(v)) for v in job.videos if os.path.isfile(v)]
            job.info.pop("temporary")
        return describe(job_id)

    @app.delete("/jobs/{job_id}", summary="Cancel a queued or running job, or take a finished one out of the list")
    def cancel_job(job_id: str, remove: bool = Query(False, description="Take it out of the list if it is finished. Its files stay")):
        if remove:
            body = describe(job_id)
            if body["status"] in TERMINAL:
                job_queue.remove(job_id) or tools and tools.remove(job_id)
                return body
        if job_queue.get_job(job_id) is not None:
            job_queue.cancel_job(job_id)
        elif tools and tools.get(job_id):
            tools.cancel(job_id)
        else:
            raise HTTPException(404, "No such job")
        return describe(job_id)

    @app.get("/jobs/{job_id}/preview", summary="Latest latent preview of a running generation (PNG)")
    def job_preview(job_id: str):
        job = job_queue.get_job(job_id)
        if job is None:
            describe(job_id)
            raise HTTPException(404, "Only generation jobs have previews")
        preview = (job.progress_data or {}).get("preview")
        if preview is None or queue_status(job) != "running":
            raise HTTPException(404, "No preview yet")
        return Response(encode_preview(preview), media_type="image/png", headers={"Cache-Control": "no-store"})

    def job_video_info(job_id: str, index: int) -> tuple[str, str]:
        """The path of a job's result video and the kind of job, or a 404."""
        job = job_queue.get_job(job_id)
        if job is not None:
            videos = [job.result] if job.result and os.path.isfile(job.result) else []
            kind = describe_queue_job(job, job_queue, settings)["kind"]
        else:
            tool_job = tools.get(job_id) if tools else None
            if tool_job is None:
                raise HTTPException(404, "No such job")
            videos, kind = tool_job.videos, tool_job.kind
        if not 0 <= index < len(videos):
            raise HTTPException(404, "No such video")
        return videos[index], kind

    def job_video_path(job_id: str, index: int) -> str:
        return job_video_info(job_id, index)[0]

    @app.get("/jobs/{job_id}/videos/{index}", summary="A result video (while a generation runs: the video so far)")
    def job_video(job_id: str, index: int, download: bool = False):
        path, kind = job_video_info(job_id, index)
        ext = os.path.splitext(path)[1].lower()
        return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
                            filename=f"{kind}-{job_id}-{index}{ext}" if download else None)

    @app.get("/jobs/{job_id}/videos/{index}/last-frame", summary="The last frame of a result video (PNG)")
    def job_last_frame(job_id: str, index: int, download: bool = False):
        path = job_video_path(job_id, index)
        try:
            frame = extract_last_frame(path)
        except ValueError as e:
            raise HTTPException(422, str(e))
        buf = io.BytesIO()
        Image.fromarray(frame).save(buf, format="PNG")
        headers = {"Content-Disposition": f'attachment; filename="{job_id}-{index}-last-frame.png"'} if download else None
        return Response(buf.getvalue(), media_type="image/png", headers=headers)

    @app.get("/jobs/{job_id}/files/{name}", summary="A side output: 'metadata' (JSON) or 'image' (the start frame)")
    def job_file(job_id: str, name: str, download: bool = False):
        job = job_queue.get_job(job_id)
        if job is None:
            describe(job_id)
            raise HTTPException(404, "No such file")
        files = queue_files(job, settings)
        if name not in files:
            raise HTTPException(404, "No such file")
        path = files[name]
        ext = os.path.splitext(path)[1].lower()
        return FileResponse(path, media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
                            filename=os.path.basename(path) if download else None)

    return app
