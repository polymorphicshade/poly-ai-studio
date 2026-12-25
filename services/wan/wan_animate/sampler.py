"""Makes the video, segment by segment.

Wan-Animate makes up to 77 frames at a time and starts the next ones from the last frames before. diffusers' pipeline
does that too, but keeps the whole video on the GPU, inputs and results. This does the same with the pipeline's own
parts and holds one segment at a time, so a long video needs no more memory than a short one.
``tests/test_sampler.py`` checks that both give the same pictures.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from PIL import Image

TRAINED_FRAMES = 77
MIN_FRAMES = 17
SAMPLERS = {"unipc": "UniPC", "dpm++": "DPM++ 2M", "euler": "Euler"}


@dataclass(frozen=True)
class Segment:
    start: int  # the first frame it looks at; its first ``carried`` ones are those the segment before ended with
    length: int
    carried: int


def plan(total: int, longest: int = TRAINED_FRAMES, carried: int = 1) -> list[Segment]:
    """Equal segments for ``total`` frames. Lengths are 4n+1, as the VAE needs it. The last one can reach over the end by a few frames."""
    longest = max(MIN_FRAMES, (longest - 1) // 4 * 4 + 1)
    count = max(1, math.ceil((total - carried) / (longest - carried)))
    length = max(MIN_FRAMES, math.ceil((math.ceil((total - carried) / count) + carried - 1) / 4) * 4 + 1)
    step = length - carried
    return [Segment(i * step, length, carried if i else 0) for i in range(count)]


def set_scheduler(pipe, name: str, shift: float) -> None:
    from diffusers import DPMSolverMultistepScheduler, FlowMatchEulerDiscreteScheduler, UniPCMultistepScheduler

    if name not in SAMPLERS:
        raise ValueError(f"sampler must be one of {', '.join(SAMPLERS)}")
    if name == "euler":
        pipe.scheduler = FlowMatchEulerDiscreteScheduler(shift=shift)
        return
    kind = UniPCMultistepScheduler if name == "unipc" else DPMSolverMultistepScheduler
    pipe.scheduler = kind(num_train_timesteps=1000, prediction_type="flow_prediction", use_flow_sigmas=True, flow_shift=shift)


class Stopped(Exception):
    """The video was cancelled."""


class Sampler:
    """One video in the making. ``segment`` has to be called for the segments in order."""

    def __init__(self, pipe, character: Image.Image, prompt: str, negative_prompt: str, size: tuple[int, int], steps: int,
                 guidance: float, seed: int, replace: bool, carried: int):
        import torch

        self.pipe, self.size, self.steps, self.guidance, self.carried = pipe, size, steps, guidance, carried
        self.mode = "replace" if replace else "animate"
        self.device = pipe._execution_device
        self.dtype = getattr(pipe, "_studio_dtype", None) or pipe.transformer.dtype
        self.generator = torch.Generator("cpu").manual_seed(seed)
        self.tail = None  # the last frames made, for the next segment
        width, height = size
        with torch.no_grad():
            self.prompt, self.negative = self._prompts(prompt, negative_prompt)
            self.image = pipe.encode_image(character, self.device).to(self.dtype)
            pixels = pipe.vae_image_processor.preprocess(character, height=height, width=width, resize_mode="fill")
            self.reference = pipe.prepare_reference_image_latents(pixels.to(self.device, torch.float32), 1, generator=self.generator, device=self.device)

    def _prompts(self, prompt: str, negative: str):
        """The text as the model reads it. It is remembered: the text encoder is slow to get onto the GPU for the same few words."""
        guided = self.guidance > 1
        known: dict = self.pipe.__dict__.setdefault("_studio_prompts", {})
        key = (prompt, negative if guided else None)
        if key not in known:
            both = self.pipe.encode_prompt(prompt=prompt, negative_prompt=negative if guided else None, do_classifier_free_guidance=guided, num_videos_per_prompt=1, max_sequence_length=512, device=self.device)
            while len(known) >= 16:
                known.pop(next(iter(known)))
            known[key] = tuple(None if t is None else t.to("cpu", self.dtype) for t in both)
        return tuple(None if t is None else t.to(self.device) for t in known[key])

    def _video(self, frames: list[Image.Image], mask: bool = False):
        import torch

        processor = self.pipe.video_processor_for_mask if mask else self.pipe.video_processor
        return processor.preprocess_video(frames, height=frames[0].height, width=frames[0].width).to(self.device, torch.float32)

    def segment(self, seg: Segment, poses: list[Image.Image], faces: list[Image.Image], background: list[Image.Image] | None = None,
                masks: list[Image.Image] | None = None, on_step: Callable[[int, Callable], None] = lambda step, estimate: None) -> np.ndarray:
        """Its new frames as (frames, height, width, 3) bytes. ``on_step`` gets the step and a function for the latents of
        what the video looks like so far, and can raise ``Stopped``."""
        import torch

        with torch.no_grad():
            return self._segment(seg, poses, faces, background, masks, on_step)

    def _segment(self, seg, poses, faces, background, masks, on_step) -> np.ndarray:
        import torch

        pipe, device, dtype = self.pipe, self.device, self.dtype
        width, height = self.size
        first = self.tail is None
        latents = pipe.prepare_latents(1, num_channels_latents=pipe.vae.config.z_dim, height=height, width=width, num_frames=seg.length,
                                       dtype=torch.float32, device=device, generator=self.generator)
        pose = pipe.prepare_pose_latents(self._video(poses), 1, generator=self.generator, device=device).to(dtype)
        face = self._video(faces).to(dtype)
        before = pipe.prepare_prev_segment_cond_latents(
            None if first else self.tail.to(device),
            background_video=self._video(background) if background else None,
            mask_video=self._video(masks, mask=True) if masks else None,
            batch_size=1, segment_frame_length=seg.length, start_frame=0 if first else seg.start, height=height, width=width,
            prev_segment_cond_frames=self.carried, task=self.mode, generator=self.generator, device=device,
        )
        known = torch.cat([self.reference, before], dim=2)
        pipe.scheduler.set_timesteps(self.steps, device=device)

        def predict(text, face, name):
            with pipe.transformer.cache_context(name):
                return pipe.transformer(
                    hidden_states=torch.cat([latents, known], dim=1).to(dtype), timestep=t.expand(1), encoder_hidden_states=text,
                    encoder_hidden_states_image=self.image, pose_hidden_states=pose, face_pixel_values=face, return_dict=False,
                )[0]

        for i, t in enumerate(pipe.scheduler.timesteps):
            noise = predict(self.prompt, face, "cond")
            if self.guidance > 1:
                without = predict(self.negative, face * 0 - 1, "uncond")
                noise = without + self.guidance * (noise - without)
            sigma = float(pipe.scheduler.sigmas[i])
            now = latents
            latents = pipe.scheduler.step(noise, t, latents, return_dict=False)[0]
            # The first latent frame belongs to the character's picture.
            on_step(i + 1, lambda now=now, noise=noise, sigma=sigma: (now - sigma * noise)[:, :, 1:])

        mean, std = _stats(pipe.vae, device, pipe.vae.dtype)
        frames = pipe.vae.decode(latents.to(pipe.vae.dtype)[:, :, 1:] * std + mean, return_dict=False)[0]
        if not first:
            frames = frames[:, :, self.carried :]
        self.tail = frames[:, :, -self.carried :].to("cpu", copy=True)
        frames = (frames[0].float() / 2 + 0.5).clamp(0, 1) * 255
        return frames.round().byte().permute(1, 2, 3, 0).cpu().numpy()


def _stats(vae, device=None, dtype=None):
    import torch

    return (torch.tensor(v, device=device, dtype=dtype).view(1, -1, 1, 1, 1) for v in (vae.config.latents_mean, vae.config.latents_std))
