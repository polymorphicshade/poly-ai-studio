"""How the new video comes out of noise, step by step. The numbers are those of Bernini's own code."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import torch
import torch.nn.functional as F

from .network import predict, source_ids, tokens

BOUNDARY = 875        # of 1000: noisier steps belong to the first half of the model
SECOND_HALF = 0.8     # how much weaker guidance is in the second one
SHIFT = 5.0           # how much of the time goes to the noisy steps
WITH_VIDEO = 1.25     # how closely the video is followed, when there are pictures too
FRAME = [-1, -2, -4]  # width, height and channels: what belongs to one moment


@dataclass
class Guidance:
    text: float = 4.0
    pictures: float = 4.5
    video: float = WITH_VIDEO

    def weaker(self) -> Guidance:
        return Guidance(self.text * SECOND_HALF, self.pictures * SECOND_HALF, self.video * SECOND_HALF)


def scheduler(steps: int, fast: bool) -> Any:
    if fast:
        # What the author of the addition for few steps found best
        from diffusers import DPMSolverMultistepScheduler

        made = DPMSolverMultistepScheduler(algorithm_type="sde-dpmsolver++", solver_order=2, prediction_type="flow_prediction", use_flow_sigmas=True, flow_shift=SHIFT)
    else:
        from diffusers import UniPCMultistepScheduler

        made = UniPCMultistepScheduler(solver_order=2, solver_type="bh2", prediction_type="flow_prediction", use_flow_sigmas=True, flow_shift=SHIFT)
    made.set_timesteps(steps)
    return made


def half_of(time: float, halves: int) -> int:
    return 0 if halves == 1 or time >= BOUNDARY else 1


def guided(x: torch.Tensor, sigma: float, without: torch.Tensor, with_text: torch.Tensor, strength: float) -> torch.Tensor:
    """Adaptive projected guidance: pushes towards the words, but less into the direction that only makes colours stronger."""
    clean_without, clean = x - sigma * without, x - sigma * with_text
    push = clean - clean_without
    push = push * torch.clamp(50 / push.norm(p=2, dim=FRAME, keepdim=True).clamp_min(1e-12), max=1)
    push, along = push.double(), F.normalize(clean.double(), dim=FRAME)
    parallel = (push * along).sum(FRAME, keepdim=True) * along
    push = (push - parallel + 0.5 * parallel).to(x.dtype)
    return (x - (clean_without + strength * push)) / sigma


def direction(model: Any, x: torch.Tensor, sigma: float, time: torch.Tensor, video: list, pictures: list, words: torch.Tensor, no_words: torch.Tensor,
              fast: bool, guidance: Guidance, check: Callable[[], None]) -> torch.Tensor:
    """One step's direction. It takes one look with ``fast``, two for a video, and four with pictures to go by."""
    def look(sources: list, text: torch.Tensor) -> torch.Tensor:
        check()
        return predict(model, x, sources, time, text)

    everything = video + pictures
    if fast:
        return look(everything, words)
    if not pictures:
        return guided(x, sigma, look(everything, no_words), look(everything, words), guidance.text)
    nothing, seen = look([], no_words), look(video, no_words)
    shown, told = look(everything, no_words), look(everything, words)
    return nothing + guidance.video * (seen - nothing) + guidance.pictures * (shown - seen) + guidance.text * (told - shown)


@torch.no_grad()
def sample(load: Callable[[int], Any], halves: int, video: torch.Tensor, pictures: list[torch.Tensor], words: torch.Tensor, no_words: torch.Tensor, steps: int, fast: bool,
           guidance: Guidance, seed: int, on_step: Callable[[int, torch.Tensor], None], check: Callable[[], None]) -> torch.Tensor:
    """``load`` gives one half of the model, and drops the other. ``video``: the latent of the one to change; the new one is as large."""
    device = video.device
    noise = torch.Generator("cpu").manual_seed(seed)
    x = torch.randn(video.shape, generator=noise, dtype=torch.float32).to(device)
    plan = scheduler(steps, fast)
    ids = source_ids(1 + len(pictures))
    model, now, sources = None, -1, []
    for i, time in enumerate(plan.timesteps):
        check()
        if (half := half_of(float(time), halves)) != now:
            model, sources = None, []
            model, now = load(half), half
            guidance = guidance.weaker() if half else guidance
            sources = [tokens(model, latent, ids[n]) for n, latent in enumerate([video, *pictures])]
        sigma = float(plan.sigmas[i])
        v = direction(model, x, sigma, time.to(device), sources[:1], sources[1:], words, no_words, fast, guidance, check)
        on_step(i + 1, x - sigma * v)
        # Only the sampler for few steps adds new noise.
        x = plan.step(v, time, x, return_dict=False, **({"generator": noise} if fast else {}))[0].float()
    return x
