"""The model files that the tools need: SpriteKiln's own list, downloaded when a tool is first used."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

log = logging.getLogger("uvicorn.error")

# Compressed versions of the two largest text encoders, from the same repositories. SpriteKiln uses the full ones, which this service's
# usual computer (24 GB on the GPU, 16 GB of RAM) can only just hold.
SMALLER = {
    "umt5_xxl_fp16.safetensors": ("umt5_xxl_fp8_e4m3fn_scaled.safetensors", 6.74),
    "qwen_2.5_vl_7b.safetensors": ("qwen_2.5_vl_7b_fp8_scaled.safetensors", 9.38),
}
# In GB, to say it before a download. The list doesn't have them.
SIZES = {
    "z_image_turbo_bf16.safetensors": 12.31, "qwen_3_4b.safetensors": 8.04, "ae.safetensors": 0.34, "flux-2-klein-4b.safetensors": 7.75,
    "flux-2-klein-base-4b.safetensors": 7.75, "flux2-vae.safetensors": 0.34, "birefnet.safetensors": 0.44, "spritekiln_zimage_pixel_art.safetensors": 0.17,
    "spritekiln_klein_pixel_art.safetensors": 0.33, "spritekiln_klein_base_4walk_sheet.safetensors": 0.09, "spritekiln_klein_2x2_multiview.safetensors": 0.08,
    "wan2.2_i2v_high_noise_14B_Q4_K_M.gguf": 9.65, "wan2.2_i2v_low_noise_14B_Q4_K_M.gguf": 9.65, "wan_2.1_vae.safetensors": 0.25,
    "spritekiln_wan22_pixel_animate.safetensors": 2.45, "wan2.2_i2v_lightning_4step_high.safetensors": 1.23, "wan2.2_i2v_lightning_4step_low.safetensors": 1.23,
    "qwen-image-edit-2511-Q4_K_M.gguf": 12.84, "qwen_image_vae.safetensors": 0.25, "qwen-image-edit-2511-multiple-angles-lora.safetensors": 0.3,
    "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors": 0.85, "moge_2_vitl_normal_fp16.safetensors": 0.66, "sam3.1_multiplex_fp16.safetensors": 1.75,
    "spritekiln_zimage_pc98.safetensors": 0.17, "spritekiln_zimage_fantasy_assets.safetensors": 0.17, "spritekiln_klein_base_tiny_treasures.safetensors": 0.05,
    "spritekiln_qwen_walk_combat_sheet.safetensors": 0.59, "anima-turbo-v1.1.safetensors": 4.18, "qwen_3_06b_base.safetensors": 1.19,
    "spritekiln_wan22_pixel_walk_high.safetensors": 0.15, "spritekiln_wan22_pixel_walk_low.safetensors": 0.15, "solstice_tileset.safetensors": 0.01,
}
TRIES = 6
CHUNK = 2**20
Report = Callable[[str, int, int], None]


class ModelError(Exception):
    """A model can't be had. The message is for people."""


@dataclass(frozen=True)
class Model:
    name: str
    directory: str
    url: str = ""    # empty: only people who are logged in there get it
    page: str = ""   # where it is from, if that isn't the address of the file

    @property
    def gb(self) -> float:
        return SIZES.get(self.name, 0)


def read_list(file: Path) -> dict[str, Model]:
    """SpriteKiln's models.json, with the smaller text encoders."""
    out = {}
    for entry in json.loads(file.read_text("utf-8")):
        name, url = entry["name"], entry.get("url") or ""
        if name in SMALLER:
            smaller, size = SMALLER[name]
            SIZES[smaller] = size
            name, url = smaller, url.replace(name, smaller)
        out[name] = Model(name, entry["directory"], url, entry.get("page") or "")
    return out


class Models:
    def __init__(self, folder: Path, known: dict[str, Model], token: str = "", offline: bool = False, transport: httpx.AsyncBaseTransport | None = None):
        """``transport``: for tests, instead of the internet."""
        self.folder, self.known, self.token, self.offline = folder, known, token, offline
        self.client = httpx.AsyncClient(transport=transport, follow_redirects=True, timeout=httpx.Timeout(60, connect=20))
        self._turn = asyncio.Lock()

    async def close(self) -> None:
        await self.client.aclose()

    def path(self, model: Model) -> Path:
        return self.folder / model.directory / model.name

    def is_there(self, model: Model) -> bool:
        return self.path(model).is_file() or self.elsewhere(model.name) is not None

    def elsewhere(self, name: str) -> str | None:
        """How ComfyUI calls a LoRA that is in a folder below the others, such as one that people have added."""
        root = self.folder / "loras"
        if (root / name).is_file():
            return None
        return next((f.relative_to(root).as_posix() for f in root.rglob(Path(name).name) if f.is_file()), None) if root.is_dir() else None

    def missing(self, names: Iterable[str]) -> list[Model]:
        """Those of ``names`` that are known and not on the disk."""
        return [m for name in dict.fromkeys(names) if (m := self.known.get(name)) and not self.is_there(m)]

    def files(self, *directories: str) -> list[str]:
        """What a loader can offer: the files that are there, and those that would be downloaded."""
        there = {f.relative_to(root).as_posix() for d in directories if (root := self.folder / d).is_dir() for f in root.rglob("*") if f.is_file() and f.suffix != ".part"}
        return sorted(there | {m.name for m in self.known.values() if m.directory in directories})

    def about(self, names: Iterable[str]) -> dict:
        """What a tool still needs, for people."""
        missing = self.missing(names)
        return {"gb": round(sum(m.gb for m in missing if m.url), 2), "files": [m.name for m in missing if m.url],
                "by_hand": [{"name": m.name, "page": m.page, "folder": m.directory} for m in missing if not m.url]}

    # ------------------------------------------------------------------ downloading

    async def fetch(self, names: Iterable[str], report: Report = lambda message, step, total: None) -> None:
        """Downloads what is missing. ``report``: what is being done, and how many MB of how many are there."""
        async with self._turn:
            missing = self.missing(names)
            if by_hand := [m for m in missing if not m.url]:
                what = "; ".join(f"{m.name} from {m.page}" for m in by_hand)
                raise ModelError(f"This needs a model that only people with an account at Civitai can download. Sign in there, download it, and add it with the file button at the top right "
                                 f"(Models, Add your own, Pixel Art LoRAs) under exactly this name: {what}")
            if missing and self.offline:
                raise ModelError(f"These models aren't there, and OFFLINE=1 keeps this service from downloading them: {', '.join(m.name for m in missing)}")
            if missing:
                self._check_room(missing)
            for number, model in enumerate(missing, 1):
                await self._download(model, f"Downloading {model.name}" + (f" ({number} of {len(missing)})" if len(missing) > 1 else ""), report)

    def _check_room(self, missing: list[Model]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        begun = sum(part.stat().st_size for m in missing if (part := self._part(m)).is_file())
        needed, free = sum(m.gb for m in missing) - begun / 1e9, shutil.disk_usage(self.folder).free / 1e9
        if free < needed + 1:
            raise ModelError(f"The models for this need {needed:.0f} GB, and the disk only has {free:.0f} GB left")

    def _part(self, model: Model) -> Path:
        file = self.path(model)
        return file.with_name(file.name + ".part")

    async def _download(self, model: Model, message: str, report: Report) -> None:
        file, part = self.path(model), self._part(model)
        file.parent.mkdir(parents=True, exist_ok=True)
        report(message, 0, 0)
        for attempt in range(1, TRIES + 1):
            try:
                await self._get(model, part, message, report)
                os.replace(part, file)
                return
            except httpx.HTTPStatusError as e:
                status = e.response.status_code
                if status in (401, 403, 404, 410):
                    raise ModelError(f"{model.name} can't be downloaded: its server answers {status}. It was at {model.url.partition('?')[0]}") from e
                problem = f"the server answers {status}"
            except (httpx.HTTPError, EOFError) as e:
                problem = str(e) or type(e).__name__
            except OSError as e:
                raise ModelError(f"{model.name} can't be stored: {e.strerror or e}") from e
            log.warning("%s, attempt %d: %s", model.name, attempt, problem)
            if attempt < TRIES:
                await asyncio.sleep(min(30, 2**attempt))
        raise ModelError(f"{model.name} can't be downloaded: {problem}. What is there is kept, and the next attempt goes on from it")

    async def _get(self, model: Model, part: Path, message: str, report: Report) -> None:
        start = part.stat().st_size if part.is_file() else 0
        headers = {"Range": f"bytes={start}-"} if start else {}
        if self.token and httpx.URL(model.url).host == "huggingface.co":  # it isn't passed on to other hosts
            headers["Authorization"] = f"Bearer {self.token}"
        async with self.client.stream("GET", model.url, headers=headers) as answer:
            if answer.status_code == 416:  # nothing more to come, or it is another file now
                if answer.headers.get("content-range", "").rpartition("/")[2] == str(start):
                    return
                part.unlink()
                raise EOFError("it begins again")
            answer.raise_for_status()
            if answer.status_code != 206:
                start = 0
            length = answer.headers.get("content-length")
            total, done = start + int(length) if length else 0, start
            with part.open("ab" if start else "wb") as out:
                async for block in answer.aiter_bytes(CHUNK):
                    await asyncio.to_thread(out.write, block)
                    done += len(block)
                    report(message, done // 10**6, total // 10**6)
        if total and done != total:
            raise EOFError("the connection was closed too early")
