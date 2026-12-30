"""Image to video, with Wan2.2-I2V-A14B: a picture and a sentence become a short video.

The model is two denoisers of the same size: one for the first steps, which decide what moves and how, and one for the
rest, which makes the details. Together they don't fit into 24 GB, and there is seldom room in RAM for the one that waits.
So only the one in use is loaded, from the disk straight onto the GPU. On larger cards both stay.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from types import SimpleNamespace

import numpy as np
from PIL import Image

from . import loras
from .models import GPU_MARGIN_GB, _plain_parameters, free_memory
from .variants import BASE_REPO, MOCK, Variant

CONFIG_REPO = "Wan-AI/Wan2.2-I2V-A14B-Diffusers"
GGUF_REPO = "QuantStack/Wan2.2-I2V-A14B-GGUF"
# Of one of the two denoisers, in GB
SIZES = {"q8_0": 15.4, "q6_k": 12.0, "q5_k_m": 10.8, "q4_k_m": 9.7, "q3_k_m": 7.2, "q2_k": 5.3, "mock": 0.0}
SHARED_GB = 11.9  # the text encoder and the VAE. They are those of Wan-Animate, so whoever has one model has them for the other
BOUNDARY = 900  # noise from here on, out of 1000, is for the first denoiser
FPS = 16  # what the model was trained with
DEFAULT_PROMPT = "What is in the picture comes to life and moves naturally."
ALPHA_PROMPT = "This video has a transparent background. "  # Wan-Alpha was trained with sentences like this one
PIXEL_ART = 256  # pictures up to this size are taken for pixel art, and keep their hard edges when they are made larger


def _files(variant: Variant) -> dict[str, str]:
    quant = variant.label.split()[-1]
    return {stage: f"{stage.title()}Noise/Wan2.2-I2V-A14B-{stage.title()}Noise-{quant}.gguf" for stage in loras.STAGES}


def download_gb(variant: Variant) -> float:
    return round(2 * SIZES[variant.name] + SHARED_GB, 1) if variant is not MOCK else 0


def is_downloaded(variant: Variant) -> bool:
    if variant is MOCK:
        return True
    from huggingface_hub import try_to_load_from_cache

    wanted = [(BASE_REPO, "text_encoder/model-00003-of-00003.safetensors"), (BASE_REPO, "vae/diffusion_pytorch_model.safetensors"), (CONFIG_REPO, "transformer/config.json")]
    return all(isinstance(try_to_load_from_cache(repo, file), str) for repo, file in [*wanted, *((GGUF_REPO, file) for file in _files(variant).values())])


def download(variant: Variant, report: Callable[[str], None]) -> tuple[str, str, dict[str, str]]:
    """The folder with the text encoder and the VAE, the one with the denoisers' config, and the denoisers' files."""
    from huggingface_hub import hf_hub_download, snapshot_download

    if not is_downloaded(variant):
        report(f"Downloading image to video, {variant.label} (up to {download_gb(variant)} GB, once)")
    shared = snapshot_download(BASE_REPO, allow_patterns=["text_encoder/*", "tokenizer/*", "vae/*"])
    config = snapshot_download(CONFIG_REPO, allow_patterns=["transformer/config.json"])
    return shared, config, {stage: hf_hub_download(GGUF_REPO, file) for stage, file in _files(variant).items()}


def frame_count(seconds: float) -> int:
    """4n+1, as the VAE needs it."""
    return max(5, round(seconds * FPS / 4) * 4 + 1)


def is_transparent(image: Image.Image) -> bool:
    if image.mode not in ("RGBA", "LA", "PA") and "transparency" not in image.info:
        return False
    return image.convert("RGBA").getchannel("A").getextrema()[0] < 250


def filter_for(image: Image.Image, k: float) -> Image.Resampling:
    return Image.Resampling.NEAREST if k >= 2 and max(image.size) <= PIXEL_ART else Image.Resampling.LANCZOS


def cut_out(images: list[Image.Image], size: tuple[int, int], margin: float) -> list[Image.Image]:
    """Transparent pictures in the middle of empty ones, with ``margin`` (a share of the size) around them to move in.
    Pictures of the same size stay in place to each other: they are the start and the end of one movement."""
    images = [image.convert("RGBA") for image in images]
    if len({image.size for image in images}) > 1:
        return [cut_out([image], size, margin)[0] for image in images]
    boxes = [box for image in images if (box := image.getchannel("A").getbbox())] or [(0, 0, *images[0].size)]
    lefts, tops, rights, bottoms = zip(*boxes)
    box = min(lefts), min(tops), max(rights), max(bottoms)
    return [_centred(image.crop(box), size, margin) for image in images]


def _centred(image: Image.Image, size: tuple[int, int], margin: float) -> Image.Image:
    room = [side * (1 - 2 * margin) for side in size]
    k = min(room[0] / image.width, room[1] / image.height)
    resample = filter_for(image, k)
    k = math.floor(k) if resample == Image.Resampling.NEAREST else k  # whole numbers, so that all pixels stay equally large
    image = image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), resample)
    out = Image.new("RGBA", size)
    out.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
    return out


def gguf_weights(file: str, device: str) -> dict:
    """The weights of a GGUF file, one after the other from the disk to where they are needed. diffusers would collect all of them in RAM first."""
    import torch
    from diffusers.quantizers.gguf.utils import GGUFParameter
    from gguf import GGMLQuantizationType, GGUFReader

    plain = (GGMLQuantizationType.F32, GGMLQuantizationType.F16)
    out = {}
    for tensor in GGUFReader(file).tensors:
        weights = torch.from_numpy(tensor.data.copy()).to(device)
        out[tensor.name] = weights if tensor.tensor_type in plain else GGUFParameter(weights, quant_type=tensor.tensor_type)
    return out


class Clips:
    """The loaded model. ``make`` makes one video."""

    def __init__(self, variant: Variant, report: Callable[[str], None]):
        import torch
        from diffusers import AutoencoderKLWan

        self.variant = variant
        self.shared, self.config, self.files = download(variant, report)
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.dtype = torch.bfloat16
        report("Loading the VAE")
        self.vae = AutoencoderKLWan.from_pretrained(self.shared, subfolder="vae", torch_dtype=torch.float32).to(self.device)
        self.vae.enable_tiling()
        self.eyes = SimpleNamespace(vae=self.vae, _execution_device=self.device)  # what the previews need of a pipeline
        self._alpha = None
        self._pipes: dict[str, object] = {}  # the denoisers that are loaded, by stage
        self._prompts: dict[tuple[str, str | None], tuple] = {}

    # ------------------------------------------------------------------ parts

    def _pipeline(self, **parts):
        """diffusers' pipeline with only some of its parts, for what it can do with them."""
        from diffusers import WanImageToVideoPipeline

        return WanImageToVideoPipeline(**{"tokenizer": None, "text_encoder": None, "vae": None, "scheduler": None, "transformer": None} | parts)

    def _read(self, prompt: str, negative: str | None, report: Callable[[str], None]) -> tuple:
        """The text as the model reads it. The text encoder is only loaded for that, and the last texts are remembered."""
        import torch

        key = (prompt, negative)
        if key not in self._prompts:
            from transformers import AutoTokenizer, BitsAndBytesConfig, UMT5EncoderModel

            report("Reading the prompt")
            self._drop()
            four_bit = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=self.dtype)
            encoder = UMT5EncoderModel.from_pretrained(self.shared, subfolder="text_encoder", quantization_config=four_bit, dtype=self.dtype, device_map={"": self.device})
            pipe = self._pipeline(tokenizer=AutoTokenizer.from_pretrained(self.shared, subfolder="tokenizer"), text_encoder=encoder)
            both = pipe.encode_prompt(prompt=prompt, negative_prompt=negative, do_classifier_free_guidance=negative is not None, num_videos_per_prompt=1, max_sequence_length=512, device=torch.device(self.device), dtype=self.dtype)
            del pipe, encoder
            free_memory()
            while len(self._prompts) >= 16:
                self._prompts.pop(next(iter(self._prompts)))
            self._prompts[key] = tuple(None if t is None else t.to("cpu", self.dtype) for t in both)
        return tuple(None if t is None else t.to(self.device) for t in self._prompts[key])

    def _drop(self) -> None:
        self._pipes.clear()
        free_memory()

    def _make_room(self, gb: float) -> None:
        """Lets go of what is loaded if the GPU has less than that left."""
        import torch

        if self._pipes:
            free_memory()
            if self.device != "cuda" or torch.cuda.mem_get_info()[0] / 1024**3 < gb:
                self._drop()

    def _denoiser(self, stage: str, adapters: dict[str, float], report: Callable[[str], None]):
        """The denoiser for a stage, with its LoRAs. The other one goes if there is no room for both, so nobody may hold on to it."""
        from diffusers import GGUFQuantizationConfig, WanTransformer3DModel

        if stage not in self._pipes:
            self._make_room(SIZES[self.variant.name] + GPU_MARGIN_GB)
            report(f"Loading the model for the {'movement' if stage == 'high' else 'details'}")
            transformer = WanTransformer3DModel.from_single_file(
                gguf_weights(self.files[stage], self.device), quantization_config=GGUFQuantizationConfig(compute_dtype=self.dtype),
                config=self.config, subfolder="transformer", torch_dtype=self.dtype, device=self.device,
            )
            _plain_parameters(transformer, self.dtype)
            self._pipes[stage] = self._pipeline(transformer=transformer)
        pipe = self._pipes[stage]
        loras.apply(pipe, adapters, report)
        return pipe.transformer

    def _noise(self, stage: str, latents, known, t, text, without, guidance: float, adapters: dict[str, float], report: Callable[[str], None]):
        """What the denoiser of that stage takes for noise."""
        import torch

        denoiser = self._denoiser(stage, adapters, report)
        seen = torch.cat([latents, known], dim=1).to(self.dtype)

        def predict(words, name):
            with denoiser.cache_context(name):
                return denoiser(hidden_states=seen, timestep=t.expand(1), encoder_hidden_states=words, return_dict=False)[0].float()

        noise = predict(text, "cond")
        if without is None:
            return noise
        base = predict(without, "uncond")
        return base + guidance * (noise - base)

    @property
    def alpha(self):
        if self._alpha is None:
            from .alpha import AlphaVAE

            self._alpha = AlphaVAE(self.vae, loras.find("transparent_vae", lambda message: None))
        return self._alpha

    # ------------------------------------------------------------------ making a video

    def _known(self, first: Image.Image, last: Image.Image | None, count: int, transparent: bool):
        """What the model is told about the pictures: which frames it knows (4 channels), and their latent (16)."""
        import torch

        from .sampler import _stats

        def film(pictures: list[Image.Image | None]):
            pixels = [None if p is None else torch.from_numpy(np.asarray(p, np.float32) / 127.5 - 1).permute(2, 0, 1) for p in pictures]
            video = torch.zeros(1, 3, count, first.height, first.width, device=self.device)
            video[0, :, 0] = pixels[0]
            if pixels[1] is not None:
                video[0, :, -1] = pixels[1]
            return video

        if transparent:
            def on_white(p):
                return p and Image.alpha_composite(Image.new("RGBA", p.size, "white"), p).convert("RGB")

            def grey(p):
                return p and Image.merge("RGB", [p.getchannel("A")] * 3)

            latent = self.alpha.encode(film([on_white(first), on_white(last)]), film([grey(first), grey(last)]))
        else:
            latent = self.vae.encode(film([first, last])).latent_dist.mode()
        mean, std = _stats(self.vae, self.device, latent.dtype)
        latent = (latent - mean) / std
        given = torch.zeros(1, 4, *latent.shape[2:], device=self.device, dtype=latent.dtype)
        given[:, :, 0] = 1
        if last is not None:
            given[:, 3, -1] = 1
        return torch.cat([given, latent], dim=1)

    def make(self, first: Image.Image, last: Image.Image | None, prompt: str, negative: str, count: int, steps: int, guidance: float, shift: float, sampler: str, seed: int,
             adapters: Callable[[str], dict[str, float]], report: Callable[[str], None], on_step: Callable[[int, Callable[[], bytes]], None]) -> np.ndarray:
        """All frames as (frames, height, width, 3) bytes, or 4 if the pictures are transparent (RGBA). ``on_step`` gets the step and a function for a preview, and can raise ``Stopped``."""
        import torch

        with torch.no_grad():
            return self._make(first, last, prompt, negative, count, steps, guidance, shift, sampler, seed, adapters, report, on_step)

    def _make(self, first, last, prompt, negative, count, steps, guidance, shift, sampler, seed, adapters, report, on_step) -> np.ndarray:
        import torch

        from .preview import Previewer
        from .sampler import _stats, set_scheduler

        transparent = first.mode == "RGBA"
        text, without = self._read(prompt, negative if guidance > 1 else None, report)
        if transparent and self._alpha is None:
            # Before anything large is loaded; downloads itself the first time.
            loras.download(loras.ADDONS["transparent_vae"], report)
        self._make_room(GPU_MARGIN_GB)
        report("Looking at the picture")
        known = self._known(first, last, count, transparent)
        holder = SimpleNamespace()
        set_scheduler(holder, sampler, shift)
        scheduler = holder.scheduler
        if sampler == "euler":  # evenly from 1 on, as the fast mode was trained; its own steps end elsewhere
            scheduler.set_timesteps(sigmas=np.linspace(1, 1 / steps, steps), device=self.device)
        else:
            scheduler.set_timesteps(steps, device=self.device)
        latents = torch.randn(1, 16, *known.shape[2:], generator=torch.Generator("cpu").manual_seed(seed)).to(self.device)
        for i, t in enumerate(scheduler.timesteps):
            stage = "high" if t >= BOUNDARY else "low"
            noise = self._noise(stage, latents, known, t, text, without, guidance, adapters(stage), report)
            sigma, now = float(scheduler.sigmas[i]), latents
            latents = scheduler.step(noise, t, latents, return_dict=False)[0]
            on_step(i + 1, lambda now=now, noise=noise, sigma=sigma: Previewer(self.eyes)(now - sigma * noise, FPS))
        report("Turning it into pictures")
        mean, std = _stats(self.vae, self.device, self.vae.dtype)
        latents = latents.to(self.vae.dtype) * std + mean
        video = torch.cat(self.alpha.decode(latents), dim=1) if transparent else self.vae.decode(latents, return_dict=False)[0]
        return ((video[0].float() / 2 + 0.5).clamp(0, 1) * 255).round().byte().permute(1, 2, 3, 0).cpu().numpy()
