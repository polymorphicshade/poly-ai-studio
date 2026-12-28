"""What the API takes."""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from poly_character.models import Part, Voice
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from .pictures import Square

QualityName = Literal["best", "live"]
LOOK = "The id of one of the face's `looks`, or `original`. Only for faces in pictures"
WHOLE = "Show the whole picture, with the rest of it as it is, instead of only the square that speaks"
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


class ChangeFace(BaseModel):
    """Only what is given changes."""

    model_config = ConfigDict(extra="forbid")
    name: Optional[Name] = None
    voice: Optional[Voice] = Field(None, description="Speaks for the face. null: none, and its mouth moves without a sound")
    square: Optional[Square] = Field(None, description="The part of the picture that speaks, in its pixels. The head and a little of the shoulders should be in it")
    quality: Optional[QualityName] = Field(None, description="What its clips are made with, unless they say something else. Not for faces in videos")
    look: Optional[str] = Field(None, max_length=40, description=f"{LOOK}. Its idle loop has to be made again after that")
    whole: Optional[bool] = Field(None, description=f"{WHOLE}. For all clips that don't say something else, and for the idle loop, which has to be made again")


class Ways(BaseModel):
    quality: Optional[QualityName] = Field(None, description="best: a clearer picture and mouth. live: can be watched while it is made. Empty: what the face uses")
    seed: Optional[int] = Field(None, ge=0, le=2**31 - 1, description="The same one moves the head the same way again. Empty: a random one")
    wait: bool = Field(False, description="Answer when the video is finished")


class ChangeLook(BaseModel):
    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] = Field(description="What changes, such as: Smiling warmly, with the mouth closed")
    look: Optional[str] = Field(None, max_length=40, description=f"What to begin with. {LOOK}. Empty: the one that is used")
    use: bool = Field(True, description="Use it from then on. false only adds it, for clips that ask for it")
    seed: Optional[int] = Field(None, ge=0, le=2**31 - 1, description="Empty: a random one")
    wait: bool = Field(False, description="Answer when it is finished")


class Shows(Ways):
    look: Optional[str] = Field(None, max_length=40, description=f"{LOOK}. Empty: the one the face uses")
    whole: Optional[bool] = Field(None, description=f"{WHOLE}. Empty: as the face has it. A face in a video always shows all of it")
    to_end: bool = Field(False, description="For a face in a video: go on to the end of the video if everything is said before that")


class Say(Shows, Part):
    """The text, and how it is said, as for a character. Without a mood, the voice speaks evenly."""

    voice: Optional[Voice] = Field(None, description="Another voice, only for this clip")
    silent: bool = Field(False, description="Leave the sound out, although there is a voice")


class Load(BaseModel):
    quality: Literal["best", "live", "video"] = Field("live", description="video: what faces in videos speak with")


class Try(BaseModel):
    voice: Voice
    parts: list[Part] = Field(min_length=1, max_length=20)
