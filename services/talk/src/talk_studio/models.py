"""What the API takes."""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from poly_character.models import Part, Voice
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .pictures import Square

QualityName = Literal["best", "live"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ChangeFace(BaseModel):
    """Only what is given changes."""

    model_config = ConfigDict(extra="forbid")
    name: Optional[Name] = None
    voice: Optional[Voice] = Field(None, description="Speaks for the face. null: none, and its mouth moves without a sound")
    square: Optional[Square] = Field(None, description="The part of the picture that speaks, in its pixels. The head and a little of the shoulders should be in it")
    quality: Optional[QualityName] = Field(None, description="What its clips are made with, unless they say something else")


class Ways(BaseModel):
    quality: Optional[QualityName] = Field(None, description="best: a clearer picture and mouth. live: can be watched while it is made. Empty: what the face uses")
    seed: Optional[int] = Field(None, ge=0, le=2**31 - 1, description="The same one moves the head the same way again. Empty: a random one")
    wait: bool = Field(False, description="Answer when the video is finished")


class Say(Ways, Part):
    """The text, and how it is said, as for a character. Without a mood, the voice speaks evenly."""

    voice: Optional[Voice] = Field(None, description="Another voice, only for this clip")
    silent: bool = Field(False, description="Leave the sound out, although there is a voice")


class Load(BaseModel):
    quality: QualityName = "live"


class Try(BaseModel):
    voice: Voice
    parts: list[Part] = Field(min_length=1, max_length=20)
