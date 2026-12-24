"""What a character is, and how one says something."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

# The moods Qwen TTS can act out. Chatterbox gets the nearest of its presets.
Emotion = Literal["neutral", "joy", "excitement", "tenderness", "calm", "sadness", "anger", "fear", "panic",
                  "surprise", "incredulity", "disgust", "sarcasm", "nervousness", "pride"]
Intensity = Literal["slight", "moderate", "strong", "extreme"]
Delivery = Literal["normal", "whisper", "soft", "breathy", "loud", "shouting", "crying", "laughing", "trembling"]
Pace = Literal["very_slow", "slow", "normal", "fast", "very_fast"]


class Part(BaseModel):
    """A stretch of a reply that is said in one way. A new one starts where the tone changes, or after a pause."""

    text: str = Field(min_length=1, max_length=8000)
    emotion: Emotion = "neutral"
    intensity: Intensity = "moderate"
    delivery: Delivery = "normal"
    pace: Pace = "normal"
    direction: str = Field("", max_length=400, description="How to say it, in plain words, as you would tell an actor. Only qwen-tts follows it")
    pause: float = Field(0, ge=0, le=5, description="Seconds of silence before it")

    @property
    def plain(self) -> bool:
        """Nothing for a voice to act out."""
        return self.emotion == "neutral" and self.delivery == "normal" and self.pace == "normal" and not self.direction


class Voice(BaseModel):
    """The sound comes from a voice file in a speech service's library. How it is used changes with every reply: the mood and the
    moment direct it, along the lines of the description."""

    model_config = ConfigDict(extra="forbid")
    engine: Literal["qwen-tts", "chatterbox"]
    id: str = Field(min_length=1, max_length=200, description="A voice from that service's library: GET /api/<engine>/voices. POST a recording there to add one")
    description: str = Field("", max_length=1500, description="In plain words: how the voice sounds and how it changes, e.g. "
                             "'Tired and husky, with an Irish accent. Gets quiet instead of loud when angry.'")
    language: str = Field("", max_length=40, description="What the character speaks, as the service names it: English for qwen-tts, en for chatterbox. "
                                                         "Empty: detect it (qwen-tts) or English (chatterbox)")

    @field_validator("description", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value


class Profile(BaseModel):
    """Everything but the name is optional."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    tagline: str = Field("", max_length=200, description="A few words shown under the name")
    personality: str = Field("", max_length=8000)
    backstory: str = Field("", max_length=16000)
    style: str = Field("", max_length=4000, description="How the character talks")
    situation: str = Field("", max_length=8000, description="Where the two are and what is going on")
    user: str = Field("", max_length=4000, description="Who you are to the character")
    greeting: str = Field("", max_length=4000, description="The character's first message")
    voice: Optional[Voice] = None
    model: str = Field("", max_length=500, description="The chat model that plays the character: a Hugging Face repo (owner/name or owner/name:QUANT), the "
                                                       "address of one of its files, or a file in CHAT_MODELS_DIR. GET /api/qwen-chat/models lists those on the "
                                                       "disk. Empty: the one Qwen Chat uses")

    @field_validator("name", "tagline", "personality", "backstory", "style", "situation", "user", "greeting", "model", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value
