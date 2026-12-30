"""Transparency for image to video, after Wan-Alpha (https://github.com/WeChatCV/Wan-Alpha, Apache-2.0).

Wan's VAE only knows three colours. Wan-Alpha puts the colours and the transparency of a video into one latent of the usual
size, so that Wan can work on both at once:

- Reading: the encoder looks at the colours and at the transparency (as a grey video), and a small network, ``Mixer``, makes one latent of both.
- Writing: the latent is decoded twice, by two decoders that are Wan's own with a LoRA each. One gives the colours, the other the transparency.
"""

from __future__ import annotations

import copy
from contextlib import contextmanager

import torch
from diffusers.models.autoencoders.autoencoder_kl_wan import WanAttentionBlock, WanCausalConv3d, WanResidualBlock, WanRMS_norm
from torch import nn


class Mixer(nn.Module):
    """Two times the encoder's features -> one latent. It goes frame by frame and remembers the last two inputs of every layer, as Wan's VAE does."""

    def __init__(self, features: int = 384, latent: int = 16):
        super().__init__()
        self.conv_in = WanCausalConv3d(2 * features, features, 1)
        self.middle = nn.ModuleList([
            WanResidualBlock(features, features), WanAttentionBlock(features), WanResidualBlock(features, features),
            WanAttentionBlock(features), WanResidualBlock(features, features),
        ])
        self.norm_out = WanRMS_norm(features, images=False)
        self.conv_out = WanCausalConv3d(features, latent, 3, padding=1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        memory = [None] * sum(isinstance(m, WanCausalConv3d) for m in self.modules())
        return torch.cat([self._frame(x[:, :, i : i + 1], memory) for i in range(x.shape[2])], dim=2)

    def _frame(self, x: torch.Tensor, memory: list) -> torch.Tensor:
        at = [0]
        x = self.conv_in(x)  # of one frame, so it has nothing to remember
        for layer in self.middle:
            x = layer(x, feat_cache=memory, feat_idx=at) if isinstance(layer, WanResidualBlock) else layer(x)
        x = nn.functional.silu(self.norm_out(x))
        before = memory[at[0]]
        memory[at[0]] = x if before is None else torch.cat([before[:, :, -1:], x], dim=2)
        return self.conv_out(x, before)


def _mixer_names(name: str) -> str:
    """Wan-Alpha's names of the layers -> those above."""
    name = name.removeprefix("middle.block.")
    if name.startswith("head."):
        return name.replace("head.0.", "norm_out.").replace("head.2.", "conv_out.")
    if name.startswith("conv1."):
        return name.replace("conv1.", "conv_in.")
    for old, new in {".residual.0.": ".norm1.", ".residual.2.": ".conv1.", ".residual.3.": ".norm2.", ".residual.6.": ".conv2."}.items():
        name = name.replace(old, new)
    return name


def with_lora(decoder: nn.Module, weights: dict[str, torch.Tensor]) -> nn.Module:
    """A copy of Wan's decoder with one of the LoRAs in it. ``weights``: ``decoder.conv1.conv3D.lora_A.default.weight`` and so on."""
    from diffusers.loaders.single_file_utils import convert_wan_vae_to_diffusers

    decoder = copy.deepcopy(decoder)
    own = dict(decoder.named_parameters())
    ups = {k: v for k, v in weights.items() if ".lora_B." in k}
    # Wan's name of the layer -> that of diffusers
    names = convert_wan_vae_to_diffusers({k.split(".lora_B.")[0].removesuffix(".conv3D") + ".weight": k for k in ups})
    for name, key in names.items():
        up, down = weights[key].float(), weights[key.replace(".lora_B.", ".lora_A.")].float()
        change = torch.einsum("or,r...->o...", up.flatten(1), down) / up.shape[1]
        target = own[name.removeprefix("decoder.")]
        with torch.no_grad():
            target += change.to(target.device, target.dtype)
    return decoder


class AlphaVAE:
    """Reads and writes transparent videos with the VAE it is given, which keeps working for others."""

    def __init__(self, vae, file: str):
        self.vae = vae
        # Most of this file belongs to the training. With mmap only what is used is read from the disk.
        weights = torch.load(file, map_location="cpu", mmap=True, weights_only=True)
        with torch.device("meta"):
            self.mixer = Mixer(vae.config.base_dim * vae.config.dim_mult[-1], vae.config.z_dim)
        self.mixer.load_state_dict({_mixer_names(k): v.data.clone() for k, v in weights.items() if k.startswith("middle.")}, assign=True)
        device = next(vae.parameters()).device
        self.mixer.to(device, vae.dtype).requires_grad_(False)
        self.colours, self.transparency = (
            with_lora(vae.decoder, {k.removeprefix(part): v.data for k, v in weights.items() if k.startswith(f"{part}decoder.")}) for part in ("vae_fgr.", "vae_pha.")
        )

    def encode(self, colours: torch.Tensor, transparency: torch.Tensor) -> torch.Tensor:
        """Both as (1, 3, frames, height, width) from -1 to 1. The latent is as the VAE gives it, not yet normalised."""
        return self.mixer(torch.cat([self._features(colours), self._features(transparency)], dim=1))

    def _features(self, video: torch.Tensor) -> torch.Tensor:
        """What the encoder knows before its last layers make a latent of it."""
        found: list[torch.Tensor] = []
        hook = self.vae.encoder.norm_out.register_forward_pre_hook(lambda module, given: found.append(given[0]))
        tiling, self.vae.use_tiling = self.vae.use_tiling, False
        try:
            self.vae.encode(video)
        finally:
            hook.remove()
            self.vae.use_tiling = tiling
        return torch.cat(found, dim=2)

    @contextmanager
    def _decoder(self, decoder: nn.Module):
        own, self.vae.decoder = self.vae.decoder, decoder
        try:
            yield
        finally:
            self.vae.decoder = own

    def decode(self, latent: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """The colours (1, 3, frames, height, width) and the transparency (1, 1, ...), from -1 to 1."""
        with self._decoder(self.colours):
            colours = self.vae.decode(latent, return_dict=False)[0]
        with self._decoder(self.transparency):
            return colours, self.vae.decode(latent, return_dict=False)[0].mean(dim=1, keepdim=True)
