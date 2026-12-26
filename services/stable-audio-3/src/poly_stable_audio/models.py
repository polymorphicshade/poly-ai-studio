"""The models: what they are for and what they can do."""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    repo: str
    max_seconds: int
    download_gb: float
    description: str

    def to_dict(self) -> dict:
        return {**asdict(self), "page": f"https://huggingface.co/{self.repo}"}


MODELS: dict[str, Model] = {m.id: m for m in (
    Model("small-sfx", "Small SFX", "stabilityai/stable-audio-3-small-sfx", 120, 3.5,
          "Made for sound effects: impacts, foley, ambience, creatures, machines. Small and fast."),
    Model("small-music", "Small Music", "stabilityai/stable-audio-3-small-music", 120, 3.5,
          "Made for short instrumental music, loops and single instruments. Small and fast."),
    Model("medium", "Medium", "stabilityai/stable-audio-3-medium", 380, 10.4,
          "The best quality, for both sound effects and music, up to 6 minutes and 20 seconds."),
)}


def get_model(model_id: str) -> Model:
    try:
        return MODELS[model_id]
    except KeyError:
        raise ValueError(f"Unknown model {model_id!r}. The models are {', '.join(MODELS)}.") from None


# Labels, ranges and advice for the web UI and the API documentation.
MIN_SECONDS = 1.0
GENERATION_OPTIONS: dict[str, dict] = {
    "steps": {
        "label": "Steps", "min": 1, "max": 50, "step": 1, "default": 8,
        "description": "How often the sound is refined. The models are made for 8. More takes longer and rarely sounds better.",
    },
    "seed": {
        "label": "Seed", "min": 0, "max": 2**31 - 1, "step": 1, "default": None,
        "description": "The same seed with the same settings gives the same sound. Leave it empty for a new one every time.",
    },
}
