"""The model itself: Wan's, as diffusers has it, with what Bernini-R adds to it.

The video to change and the pictures to go by are read together with the new video, as more of the same. To tell them apart, each of them
is turned by a phase of its own, on top of the usual ones for the place and the time.

The weights are read from the file straight to the GPU, one by one. So they never have to fit into RAM.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

from .weights import Net

DTYPE = torch.bfloat16
HEAD = 128                                      # numbers per attention head, in both models
AXES = 44, 42, 42                               # how many of them tell the time, the height and the width
SOURCES = 5                                     # more sources than that were not trained: their phases are spread over the same range
EXACT = ("time_embedder", "scale_shift_table", "norm2")  # what diffusers keeps in full precision

# Wan's own names for the parts of the model, and those of diffusers
NAMES = [(re.compile(old), new) for old, new in (
    (r"\bself_attn\b", "attn1"), (r"\bcross_attn\b", "attn2"), (r"(attn[12])\.([qkv])\b", r"\1.to_\2"), (r"(attn[12])\.o\b", r"\1.to_out.0"),
    (r"\bffn\.0\b", "ffn.net.0.proj"), (r"\bffn\.2\b", "ffn.net.2"), (r"\bnorm3\b", "norm2"), (r"^head\.head\b", "proj_out"), (r"^head\.modulation$", "scale_shift_table"),
    (r"\bmodulation$", "scale_shift_table"), (r"^(text|time)_embedding\.0\b", r"condition_embedder.\1_embedder.linear_1"),
    (r"^(text|time)_embedding\.2\b", r"condition_embedder.\1_embedder.linear_2"), (r"^time_projection\.1\b", "condition_embedder.time_proj"),
)]


def name_of(old: str) -> str:
    for pattern, new in NAMES:
        old = pattern.sub(new, old)
    return old


# ------------------------------------------------------------------ weights


class Packed(nn.Module):
    """A linear layer whose weights stay as small as they are in the GGUF file, and are only unpacked while they are used."""

    def __init__(self, data: torch.Tensor, kind: Any, bias: nn.Parameter | None):
        super().__init__()
        self.register_buffer("data", data, persistent=False)
        self.kind, self.bias = kind, bias

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        from diffusers.quantizers.gguf.utils import GGUFParameter, dequantize_gguf_tensor

        weight = dequantize_gguf_tensor(GGUFParameter(self.data, quant_type=self.kind)).to(x.dtype)
        return F.linear(x, weight, None if self.bias is None else self.bias.to(x.dtype))


def _read(path: Path) -> Iterator[tuple[str, torch.Tensor, Any]]:
    """Name, numbers and, if they are packed, how. From the disk one at a time."""
    if path.suffix != ".gguf":
        from safetensors import safe_open

        with safe_open(str(path), "pt") as file:
            for name in file.keys():
                yield name, file.get_tensor(name), None
        return
    from gguf import GGMLQuantizationType as Kind, GGUFReader

    for tensor in GGUFReader(str(path)).tensors:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # it can't be written to, and nobody does
            data = torch.from_numpy(np.asarray(tensor.data))
        if tensor.tensor_type == Kind.BF16:
            yield tensor.name, data.view(torch.uint8).view(torch.bfloat16), None
        else:
            yield tensor.name, data, None if tensor.tensor_type in (Kind.F32, Kind.F16) else tensor.tensor_type


def _empty(net: Net) -> nn.Module:
    from accelerate import init_empty_weights
    from diffusers import WanTransformer3DModel

    with init_empty_weights():
        return WanTransformer3DModel(num_attention_heads=net.heads, attention_head_dim=HEAD, num_layers=net.layers, ffn_dim=net.inner, in_channels=16, out_channels=16)


def load(path: Path, net: Net, device: str = "cuda") -> nn.Module:
    model = _empty(net)
    for old, data, kind in _read(path):
        name = name_of(old)
        place, _, leaf = name.rpartition(".")
        try:
            module = model.get_submodule(place)
            wanted = getattr(module, leaf)
        except AttributeError as e:
            raise ValueError(f"The model file has a part that doesn't belong to this model: {old}") from e
        if kind is not None:
            setattr(model.get_submodule(place.rpartition(".")[0]), place.rpartition(".")[2], Packed(data.to(device, copy=True), kind, module.bias))
            continue
        exact = leaf == "bias" or any(part in name for part in EXACT)
        data = data.to(device, torch.float32 if exact else DTYPE, copy=True).reshape(wanted.shape)
        module.register_parameter(leaf, nn.Parameter(data, requires_grad=False))
    if missing := [name for name, p in model.named_parameters() if p.is_meta]:
        raise ValueError(f"The model file is not complete: {', '.join(missing[:3])}")
    for module in model.modules():  # packed layers turn theirs into what they need, and these don't
        if isinstance(module, (nn.Linear, nn.Conv3d)) and module.bias is not None:
            module.bias.data = module.bias.data.to(module.weight.dtype)
    return model.eval()


PARTS = {"lora_down.weight": "down", "lora_up.weight": "up", "alpha": "alpha", "diff": "diff", "diff_b": "diff_b"}


def _addition(path: Path, modules: set[str]) -> dict[str, dict[str, torch.Tensor]]:
    """What a LoRA has for each layer."""
    from safetensors import safe_open

    flat = {name.replace(".", "_"): name for name in modules}
    found: dict[str, dict[str, torch.Tensor]] = {}
    with safe_open(str(path), "pt") as file:
        for key in file.keys():
            part = next((p for p in sorted(PARTS, key=len, reverse=True) if key.endswith(f".{p}")), None)
            base = key[: -len(part) - 1] if part else ""
            name = name_of(base.removeprefix("diffusion_model.")) if base.startswith("diffusion_model.") else flat.get(base.removeprefix("lora_unet_").lstrip("_"), "")
            if name not in modules:
                raise ValueError(f"The addition {path.name} doesn't fit the model: {key}")
            found.setdefault(name, {})[PARTS[part]] = file.get_tensor(key)
    return found


@torch.no_grad()
def add(model: nn.Module, path: Path, strength: float = 1.0) -> None:
    """Puts a LoRA into the model, for good. It isn't merged into the packed weights: they would have to be packed again."""
    layers = {name: module for name, module in model.named_modules() if isinstance(module, Packed) or getattr(module, "weight", None) is not None}
    for name, parts in _addition(path, set(layers)).items():
        module = layers[name]
        device = next((t.device for t in (*module.parameters(recurse=False), *module.buffers(recurse=False))))
        if (diff := parts.get("diff")) is not None:
            if isinstance(module, Packed):
                raise ValueError(f"The addition {path.name} needs a model that isn't compressed")
            module.weight.data += strength * diff.to(device, module.weight.dtype).reshape(module.weight.shape)
        if (diff := parts.get("diff_b")) is not None:
            module.bias.data += strength * diff.to(device, module.bias.dtype)
        if "down" in parts:
            down, up = parts["down"], parts["up"]
            scale = strength * (parts["alpha"].item() / down.shape[0] if "alpha" in parts else 1.0)
            module.register_forward_hook(_hook(down.to(device, DTYPE), (up * scale).to(device, DTYPE)))


def _hook(down: torch.Tensor, up: torch.Tensor):
    def more(_module: nn.Module, args: tuple, out: torch.Tensor) -> torch.Tensor:
        return out + F.linear(F.linear(args[0].to(down.dtype), down), up).to(out.dtype)

    return more


# ------------------------------------------------------------------ running it


def _speeds(size: int, device: Any) -> torch.Tensor:
    return 10000.0 ** (-torch.arange(0, size, 2, dtype=torch.float64, device=device) / size)


def phases(grid: tuple[int, int, int], source: float, device: Any) -> tuple[torch.Tensor, torch.Tensor]:
    """How each token is turned in attention. ``source``: 0 for the new video, 1 and up for what it goes by."""
    angles = []
    for axis, (count, size) in enumerate(zip(grid, AXES)):
        turn = torch.outer(torch.arange(count, dtype=torch.float64, device=device), _speeds(size, device))
        angles.append(turn.reshape([count if i == axis else 1 for i in range(3)] + [-1]).expand(*grid, -1))
    turn = torch.cat(angles, -1).reshape(1, -1, 1, HEAD // 2) + source * _speeds(HEAD, device)
    turn = turn.repeat_interleave(2, -1)
    return turn.cos().float(), turn.sin().float()


def source_ids(count: int) -> list[float]:
    return np.linspace(1, SOURCES, count).tolist() if count > SOURCES else [float(i) for i in range(1, count + 1)]


def tokens(model: nn.Module, latent: torch.Tensor, source: float) -> tuple[torch.Tensor, tuple[torch.Tensor, torch.Tensor]]:
    """``latent``: (1, 16, time, height, width). Four neighbours become one token."""
    _, _, t, h, w = latent.shape
    embedded = model.patch_embedding(latent.to(DTYPE)).flatten(2).transpose(1, 2).contiguous()
    return embedded, phases((t, h // 2, w // 2), source, latent.device)


def predict(model: nn.Module, latent: torch.Tensor, sources: list[tuple], time: torch.Tensor, text: torch.Tensor) -> torch.Tensor:
    """The direction in which the ``latent`` of the new video has to go. ``sources``: tokens() of what it goes by."""
    b, _, t, h, w = latent.shape
    mine, turned = tokens(model, latent, 0)
    hidden = torch.cat([*(s[0] for s in sources), mine], 1)
    rotary = tuple(torch.cat([*(s[1][i] for s in sources), turned[i]], 1) for i in range(2))
    temb, projected, text, _ = model.condition_embedder(time.expand(b), text)
    projected = projected.unflatten(1, (6, -1))
    for block in model.blocks:
        hidden = block(hidden, text, projected, rotary)
    hidden = hidden[:, -mine.shape[1] :]  # only the new video matters
    shift, scale = (model.scale_shift_table + temb.unsqueeze(1)).chunk(2, 1)
    hidden = (model.norm_out(hidden.float()) * (1 + scale) + shift).type_as(hidden)
    out = model.proj_out(hidden).float().reshape(b, t, h // 2, w // 2, 1, 2, 2, -1)
    return out.permute(0, 7, 1, 4, 2, 5, 3, 6).flatten(6, 7).flatten(4, 5).flatten(2, 3)
