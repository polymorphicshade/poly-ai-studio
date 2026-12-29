"""Downloading variants from the Hugging Face Hub and turning them into pipelines."""

from __future__ import annotations

import ctypes
import gc
import logging
import sys
from collections.abc import Callable
from pathlib import Path

from .variants import BASE_REPO, GGUF_REPO, Variant

log = logging.getLogger(__name__)

# Never needed for inference.
_IGNORE_ALWAYS = ["assets/*", "*.png", "*.jpg", "*.webp", "*.md"]
_TRANSFORMER_WEIGHTS = ["transformer/*.safetensors"]

# What ``auto`` offloading leaves free beside the weights: RAM for everything else on the computer (the
# ControlNet alone takes 4 GB of it), and GPU memory to sample with.
RAM_MARGIN_GB = 8
GPU_MARGIN_GB = 8


def _base_ignore(variant: Variant) -> list[str]:
    ignore = list(_IGNORE_ALWAYS)
    if variant.quant == "gguf":
        # The denoiser comes from the GGUF file; only its config is needed from the base repo.
        ignore += _TRANSFORMER_WEIGHTS
    return ignore


def is_downloaded(variant: Variant) -> bool:
    """True when every file the variant needs is already in the local HF cache."""
    if variant.name == "mock":
        return True
    from huggingface_hub import snapshot_download, try_to_load_from_cache

    try:
        snapshot_download(variant.repo, ignore_patterns=_base_ignore(variant), local_files_only=True)
    except Exception:
        return False
    if variant.gguf_file:
        hit = try_to_load_from_cache(GGUF_REPO, variant.gguf_file)
        if not isinstance(hit, str):
            return False
    return True


def download(variant: Variant, report: Callable[[str], None] | None = None) -> tuple[str, str | None]:
    """Fetch (or reuse cached) files for ``variant``; returns (pipeline dir, gguf path or None)."""
    from huggingface_hub import hf_hub_download, snapshot_download

    report = report or (lambda msg: log.info(msg))
    if variant.name == "mock":
        return "", None
    report(f"Downloading {variant.repo} (cached files are reused)")
    path = snapshot_download(variant.repo, ignore_patterns=_base_ignore(variant))
    gguf_path = None
    if variant.gguf_file:
        report(f"Downloading {GGUF_REPO}/{variant.gguf_file}")
        gguf_path = hf_hub_download(GGUF_REPO, variant.gguf_file)
    report("Download complete")
    return path, gguf_path


def free_memory() -> None:
    """Return the memory of dropped models to the system."""
    gc.collect()
    torch = sys.modules.get("torch")
    if torch is not None and torch.cuda.is_initialized():
        torch.cuda.empty_cache()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)  # glibc keeps freed memory otherwise
        except (OSError, AttributeError):
            pass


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
    """Where a loaded pipeline's weights go. ``auto`` keeps everything on a GPU that can hold any variant.
    On others, only the part in use is there and the rest waits in RAM ("model"), unless the RAM has no room
    for it (the system would kill this process) and the GPU does.
    """
    if offload != "auto":
        return offload
    import torch

    if not torch.cuda.is_available() or torch.cuda.get_device_properties(0).total_memory / 1024**3 >= 40:
        return "none"
    on_gpu, in_ram = placed_gb(pipe)
    ram, vram = available_ram_gb(), torch.cuda.mem_get_info()[0] / 1024**3
    if ram is None or on_gpu + RAM_MARGIN_GB <= ram:
        return "model"
    mode = "none" if in_ram + GPU_MARGIN_GB <= vram else "model"
    log.warning(
        "Only %.1f GB of RAM is available, too little to move %.1f GB of the model there%s", ram, on_gpu,
        ", so all of it stays on the GPU" if mode == "none" else f". The GPU has no room for it either ({vram:.1f} GB free)",
    )
    return mode


def check_ram(variant: Variant, path: str, offload: str) -> None:
    """Refuse a model that isn't quantized if the RAM can't hold it: all of it goes there before any of it is on the
    GPU, and the system would come to a halt or kill programs. Quantized ones go to the GPU bit by bit."""
    if variant.quant != "none" or offload != "auto":
        return
    ram = available_ram_gb()
    size = sum(p.stat().st_size for p in Path(path).glob("*/*.safetensors")) / 1024**3
    if ram is not None and size > ram:
        raise RuntimeError(
            f"{variant.label} needs {size:.0f} GB of free RAM, and only {ram:.0f} GB is free, so the computer would run "
            "out of memory. Choose a quantized model, such as GGUF Q8_0"
        )


def _dequantize_non_linear_gguf_params(model, dtype) -> None:
    """Turn GGUF-typed parameters outside linear layers into plain tensors.

    diffusers keeps BF16 tensors from a GGUF file as raw byte buffers and only GGUFLinear knows
    to dequantize them, so elementwise uses such as norm weights (e.g. ``txt_in.text_norm``)
    would otherwise operate on bytes and fail with a shape mismatch.
    """
    import torch
    from diffusers.quantizers.gguf.utils import GGUFLinear, GGUFParameter, dequantize_gguf_tensor

    for module in model.modules():
        if isinstance(module, GGUFLinear):
            continue
        for name, param in list(module.named_parameters(recurse=False)):
            if isinstance(param, GGUFParameter):
                plain = dequantize_gguf_tensor(param).to(dtype)
                setattr(module, name, torch.nn.Parameter(plain.as_subclass(torch.Tensor), requires_grad=False))


def build_pipeline(variant: Variant, offload: str = "auto", report: Callable[[str], None] | None = None):
    report = report or (lambda msg: log.info(msg))
    if variant.name == "mock":
        from .mock import MockPipeline

        return MockPipeline()

    import torch
    from diffusers import PipelineQuantizationConfig, QwenImage21Pipeline

    path, gguf_path = download(variant, report)
    check_ram(variant, path, offload)
    dtype = torch.bfloat16
    components: dict = {}
    quant_mapping: dict = {}

    if variant.quant == "gguf":
        from diffusers import GGUFQuantizationConfig, QwenImage21Transformer2DModel

        report(f"Loading GGUF denoiser {variant.gguf_file}")
        components["transformer"] = QwenImage21Transformer2DModel.from_single_file(
            gguf_path,
            quantization_config=GGUFQuantizationConfig(compute_dtype=dtype),
            config=path,
            subfolder="transformer",
            torch_dtype=dtype,
        )
        _dequantize_non_linear_gguf_params(components["transformer"], dtype)
    elif variant.quant in ("bnb4", "bnb8"):
        from diffusers import BitsAndBytesConfig as DiffusersBnbConfig

        if variant.quant == "bnb4":
            quant_mapping["transformer"] = DiffusersBnbConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=dtype
            )
        else:
            quant_mapping["transformer"] = DiffusersBnbConfig(load_in_8bit=True)

    if variant.quantize_text_encoder:
        from transformers import BitsAndBytesConfig as TransformersBnbConfig

        quant_mapping["text_encoder"] = TransformersBnbConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=dtype
        )

    report(f"Loading pipeline from {variant.repo}")
    pipe = QwenImage21Pipeline.from_pretrained(
        path,
        dtype=dtype,
        quantization_config=PipelineQuantizationConfig(quant_mapping=quant_mapping) if quant_mapping else None,
        **components,
    )

    free_memory()  # what loading left behind
    mode = resolve_offload(offload, pipe)
    report(f"Placing model (offload={mode})")
    if mode == "model":
        pipe.enable_model_cpu_offload()
    elif mode == "sequential":
        pipe.enable_sequential_cpu_offload()
    elif torch.cuda.is_available():
        pipe.to("cuda")
    pipe.set_progress_bar_config(disable=True)
    return pipe


__all__ = ["BASE_REPO", "build_pipeline", "download", "is_downloaded", "resolve_offload"]
