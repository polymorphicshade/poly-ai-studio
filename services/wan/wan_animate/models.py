"""Downloading the models and putting them together."""

from __future__ import annotations

import ctypes
import gc
import logging
import sys
from collections.abc import Callable

from .variants import BASE_REPO, GGUF_REPO, MOCK, Variant

log = logging.getLogger(__name__)

OFFLOAD_MODES = ("auto", "none", "model")
# The denoiser comes from the GGUF file; only its config is needed from Wan's repository.
_IGNORE = ["assets/*", "*.png", "*.jpg", "*.webp", "*.mp4", "*.md", "transformer/*.safetensors", "transformer/*.bin"]
# What ``auto`` leaves free beside the weights: RAM for everything else on the computer, and GPU memory to sample with.
RAM_MARGIN_GB = 4
GPU_MARGIN_GB = 9


def is_downloaded(variant: Variant) -> bool:
    if variant is MOCK:
        return True
    from huggingface_hub import snapshot_download, try_to_load_from_cache

    try:
        snapshot_download(BASE_REPO, ignore_patterns=_IGNORE, local_files_only=True)
    except Exception:
        return False
    return isinstance(try_to_load_from_cache(GGUF_REPO, variant.gguf_file), str)


def download(variant: Variant, report: Callable[[str], None]) -> tuple[str, str]:
    """The folder with everything but the denoiser, and the denoiser's file."""
    from huggingface_hub import hf_hub_download, snapshot_download

    if not is_downloaded(variant):
        report(f"Downloading {variant.label} (up to {variant.to_dict()['approx_download_gb']} GB, once)")
    return snapshot_download(BASE_REPO, ignore_patterns=_IGNORE), hf_hub_download(GGUF_REPO, variant.gguf_file)


def free_memory() -> float | None:
    """Gives the memory of dropped models back to the system. Returns how much of the GPU this process still holds, in GB."""
    gc.collect()
    torch = sys.modules.get("torch")
    held = None
    if torch is not None and torch.cuda.is_available() and torch.cuda.is_initialized():
        torch.cuda.empty_cache()
        held = round(torch.cuda.memory_reserved() / 1024**3, 2)
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)  # glibc keeps freed memory otherwise
        except (OSError, AttributeError):
            pass
    return held


def available_ram_gb(file: str = "/proc/meminfo") -> float | None:
    """The RAM that can still be used, all apps included. None where there is no such file (Windows)."""
    try:
        with open(file, encoding="ascii") as f:
            return next(int(line.split()[1]) for line in f if line.startswith("MemAvailable:")) / 1024**2
    except (OSError, ValueError, StopIteration):
        return None


def placed_gb(pipe) -> tuple[float, float]:
    """How much of a pipeline's weights is on the GPU, and how much in RAM."""
    import torch

    size = {True: 0, False: 0}
    for module in pipe.components.values():
        if isinstance(module, torch.nn.Module):
            for tensor in (*module.parameters(), *module.buffers()):
                size[tensor.device.type == "cuda"] += tensor.numel() * tensor.element_size()
    return size[True] / 1024**3, size[False] / 1024**3


def resolve_offload(offload: str, pipe) -> str:
    """Where the weights go. ``none``: all on the GPU. ``model``: only the part in use, and the rest waits in RAM.
    ``auto`` is ``model`` on cards under 40 GB, unless the RAM has no room for the rest and the GPU does.
    """
    if offload not in OFFLOAD_MODES:
        raise ValueError(f"offload must be one of {', '.join(OFFLOAD_MODES)}")
    if offload != "auto":
        return offload
    import torch

    if not torch.cuda.is_available() or torch.cuda.get_device_properties(0).total_memory / 1024**3 >= 40:
        return "none"
    on_gpu, in_ram = placed_gb(pipe)
    ram, vram = available_ram_gb(), torch.cuda.mem_get_info()[0] / 1024**3
    if ram is None or on_gpu + RAM_MARGIN_GB <= ram or in_ram + GPU_MARGIN_GB > vram:
        return "model"
    log.warning("Only %.1f GB of RAM is available, so the whole model stays on the GPU", ram)
    return "none"


def _plain_parameters(model, dtype) -> None:
    """Only linear layers know how to read a GGUF file's packed numbers. Everything else needs plain ones."""
    import torch
    from diffusers.quantizers.gguf.utils import GGUFLinear, GGUFParameter, dequantize_gguf_tensor

    for module in model.modules():
        if isinstance(module, GGUFLinear):
            continue
        for name, param in list(module.named_parameters(recurse=False)):
            if isinstance(param, GGUFParameter):
                plain = dequantize_gguf_tensor(param).to(dtype)
                setattr(module, name, torch.nn.Parameter(plain.as_subclass(torch.Tensor), requires_grad=False))


def build_pipeline(variant: Variant, offload: str, report: Callable[[str], None]):
    import torch
    from diffusers import AutoencoderKLWan, GGUFQuantizationConfig, PipelineQuantizationConfig, WanAnimatePipeline, WanAnimateTransformer3DModel
    from transformers import BitsAndBytesConfig, CLIPVisionModel

    path, gguf = download(variant, report)
    report(f"Loading {variant.label}")
    dtype = torch.bfloat16
    transformer = WanAnimateTransformer3DModel.from_single_file(
        gguf, quantization_config=GGUFQuantizationConfig(compute_dtype=dtype), config=path, subfolder="transformer", torch_dtype=dtype
    )
    _plain_parameters(transformer, dtype)
    # The text encoder is 11 GB otherwise. The VAE and the image encoder are small, and more exact in full precision.
    four_bit = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=dtype)
    pipe = WanAnimatePipeline.from_pretrained(
        path,
        transformer=transformer,
        vae=AutoencoderKLWan.from_pretrained(path, subfolder="vae", torch_dtype=torch.float32),
        image_encoder=CLIPVisionModel.from_pretrained(path, subfolder="image_encoder", torch_dtype=torch.float32),
        quantization_config=PipelineQuantizationConfig(quant_mapping={"text_encoder": four_bit}),
        torch_dtype=dtype,
    )
    free_memory()  # what loading left behind
    mode = resolve_offload(offload, pipe)
    report(f"Moving the model into place ({mode})")
    if mode == "model":
        pipe.enable_model_cpu_offload()
    elif torch.cuda.is_available():
        pipe.to("cuda")
    pipe.vae.enable_tiling()  # so that its memory doesn't grow with the size of the picture
    pipe.set_progress_bar_config(disable=True)
    pipe._studio_dtype = dtype
    return pipe
