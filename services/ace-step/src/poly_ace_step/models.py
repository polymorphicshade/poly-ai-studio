"""The models, what they can do, and the values ACE-Step understands."""

from __future__ import annotations

import re
from dataclasses import dataclass

SIMPLE_TASKS = ("generate", "cover", "repaint", "extend")
TRACK_TASKS = ("extract", "add", "complete")  # only the base models know these


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    folder: str  # the name of the checkpoint
    repo: str
    download_gb: float
    steps: int
    description: str
    turbo: bool = False
    tasks: tuple[str, ...] = SIMPLE_TASKS

    @property
    def shift(self) -> float:
        return 3.0 if self.turbo else 1.0

    def to_dict(self) -> dict:
        return {"id": self.id, "label": self.label, "description": self.description, "download_gb": self.download_gb,
                "turbo": self.turbo, "tasks": list(self.tasks), "defaults": {"steps": self.steps, "guidance": None if self.turbo else 7.0, "shift": self.shift}}


# The repository that has the turbo model and everything the other models need too.
MAIN_REPO = "ACE-Step/Ace-Step1.5"
MAIN_GB = 10.1
ALL = SIMPLE_TASKS + TRACK_TASKS

MODELS: dict[str, Model] = {m.id: m for m in (
    Model("turbo", "Turbo", "acestep-v15-turbo", MAIN_REPO, 0, 8, "Fast and clean: a song in seconds. The best one to start with.", True),
    Model("xl-turbo", "Turbo XL", "acestep-v15-xl-turbo", "ACE-Step/acestep-v15-xl-turbo", 20, 8,
          "Twice the size of Turbo: better sound, a little slower.", True),
    Model("sft", "SFT", "acestep-v15-sft", "ACE-Step/acestep-v15-sft", 4.8, 50,
          "Many more steps than Turbo: slower, with more detail, and it follows the description more closely."),
    Model("xl-sft", "SFT XL", "acestep-v15-xl-sft", "ACE-Step/acestep-v15-xl-sft", 20, 50, "Twice the size of SFT: the most detail, and the slowest."),
    Model("base", "Base", "acestep-v15-base", "ACE-Step/acestep-v15-base", 4.8, 50,
          "Knows every task: also takes a track out of a song, adds one, or completes the arrangement.", tasks=ALL),
    Model("xl-base", "Base XL", "acestep-v15-xl-base", "ACE-Step/acestep-v15-xl-base", 20, 50, "Twice the size of Base, for the same tasks.", tasks=ALL),
)}
PLANNERS: dict[str, tuple[str, str]] = {  # folder and repository
    "0.6b": ("acestep-5Hz-lm-0.6B", "ACE-Step/acestep-5Hz-lm-0.6B"),
    "1.7b": ("acestep-5Hz-lm-1.7B", MAIN_REPO),
    "4b": ("acestep-5Hz-lm-4B", "ACE-Step/acestep-5Hz-lm-4B"),
}

LANGUAGES = {
    "en": "English", "zh": "Chinese", "yue": "Cantonese", "ja": "Japanese", "ko": "Korean", "es": "Spanish", "fr": "French", "de": "German",
    "it": "Italian", "pt": "Portuguese", "ru": "Russian", "ar": "Arabic", "az": "Azerbaijani", "bn": "Bengali", "bg": "Bulgarian", "ca": "Catalan",
    "hr": "Croatian", "cs": "Czech", "da": "Danish", "nl": "Dutch", "fi": "Finnish", "el": "Greek", "ht": "Haitian Creole", "he": "Hebrew",
    "hi": "Hindi", "hu": "Hungarian", "is": "Icelandic", "id": "Indonesian", "la": "Latin", "lt": "Lithuanian", "ms": "Malay", "ne": "Nepali",
    "no": "Norwegian", "fa": "Persian", "pl": "Polish", "pa": "Punjabi", "ro": "Romanian", "sa": "Sanskrit", "sr": "Serbian", "sk": "Slovak",
    "sw": "Swahili", "sv": "Swedish", "tl": "Tagalog", "ta": "Tamil", "te": "Telugu", "th": "Thai", "tr": "Turkish", "uk": "Ukrainian",
    "ur": "Urdu", "vi": "Vietnamese",
}
TRACKS = {
    "vocals": "Vocals", "backing_vocals": "Backing vocals", "drums": "Drums", "percussion": "Percussion", "bass": "Bass", "guitar": "Guitar",
    "keyboard": "Keyboard", "synth": "Synth", "strings": "Strings", "brass": "Brass", "woodwinds": "Woodwinds", "fx": "Effects",
}
TIME_SIGNATURES = {"2": "2/4", "3": "3/4", "4": "4/4", "6": "6/8"}
KEYS = [f"{note} {mode}" for mode in ("major", "minor") for note in ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")]
MIN_SECONDS, MAX_SECONDS = 10, 600
MIN_BPM, MAX_BPM = 30, 300
MAX_CAPTION, MAX_LYRICS = 512, 4096  # characters; ACE-Step cuts off the rest
INSTRUMENTAL = "[Instrumental]"

# Labels, ranges and advice for the web UI and the API documentation. The defaults depend on the model.
GENERATION_OPTIONS: dict[str, dict] = {
    "steps": {
        "label": "Steps", "min": 1, "max": 100, "step": 1,
        "description": "How often the music is refined. The Turbo models are made for 8 and can't do more; the others need 32 to 100.",
    },
    "guidance": {
        "label": "Guidance", "min": 1, "max": 15, "step": 0.1,
        "description": "How strictly to follow the description and the lyrics. Too high sounds harsh. The Turbo models don't have it.",
    },
    "shift": {
        "label": "Shift", "min": 1, "max": 5, "step": 0.1,
        "description": "Higher spends more of the steps on the structure of the song, lower more on its details.",
    },
    "seed": {
        "label": "Seed", "min": 0, "max": 2**31 - 1, "step": 1,
        "description": "The same seed with the same settings gives nearly the same music. Leave it empty for something new every time.",
    },
}


def get_model(model_id: str) -> Model:
    try:
        return MODELS[model_id]
    except KeyError:
        raise ValueError(f"Unknown model {model_id!r}. The models are {', '.join(MODELS)}.") from None


def check_key(key: str) -> str:
    """The way ACE-Step writes a key, e.g. 'F# minor'."""
    match = re.fullmatch(r"([A-Ga-g])\s*(#|b|♯|♭)?\s*(major|minor)", key.strip(), re.I)
    if not match:
        raise ValueError(f"Unknown key {key!r}. Write it like 'C major' or 'F# minor'.")
    note, accidental, mode = match.groups()
    return f"{note.upper()}{(accidental or '').lower()} {mode.lower()}"
