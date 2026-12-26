"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Settings:
    # "ace-step" runs the real models; "mock" makes placeholder tones (no GPU, no downloads).
    backend: str = field(default_factory=lambda: os.environ.get("ACE_STEP_BACKEND") or "ace-step")
    device: str = field(default_factory=lambda: os.environ.get("ACE_STEP_DEVICE") or "auto")  # auto | cuda | cpu
    # The music model used when a request doesn't name one (see models.py).
    model: str = field(default_factory=lambda: os.environ.get("ACE_STEP_MODEL") or "turbo")
    # The language model that plans songs and writes lyrics: 0.6b, 1.7b or 4b.
    planner: str = field(default_factory=lambda: os.environ.get("ACE_STEP_PLANNER") or "1.7b")
    # Keep the parts of the models that aren't in use in RAM: for cards with less memory. Slower.
    offload: bool = field(default_factory=lambda: (os.environ.get("ACE_STEP_OFFLOAD") or "0").lower() not in ("0", "false", "no", "off"))
    # Where the models are. ACE-Step also writes its model code there.
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("ACE_STEP_DATA_DIR") or Path.cwd() / "data"))

    @property
    def checkpoints(self) -> Path:
        return self.data_dir / "checkpoints"
