"""What a character is like at heart, and how that shows in the voice when it feels something else.

The chat model is told about the temperament too (see mind.py), and lets it into the words. A model forgets such things when a moment
is strong, so the voice doesn't depend on it: each part of a reply gets an undertone, worked out here from the character's sliders.
"""

from __future__ import annotations

from typing import Mapping, TypeVar

from .models import Manner

# How much of the temperament (in percent) is left to hear: the stronger a mood of the moment, the more it covers.
LEFT = {"slight": 100, "moderate": 75, "strong": 50, "extreme": 25}
LEVELS = ((75, "strong"), (40, "moderate"), (10, "slight"))

M = TypeVar("M", bound=Manner)


def tint(part: M, temperament: Mapping[str, int]) -> M:
    """The part with an undertone of the strongest leaning that isn't its own mood already, if enough of it is left to hear."""
    leanings = [(weight, mood) for mood, weight in temperament.items() if mood != part.emotion]
    if not leanings:
        return part
    weight, mood = max(leanings, key=lambda leaning: leaning[0])
    heard = weight * (100 if part.emotion == "neutral" else LEFT[part.intensity]) / 100
    level = next((level for least, level in LEVELS if heard >= least), None)
    return part.model_copy(update={"undertone": mood, "undertone_intensity": level}) if level else part
