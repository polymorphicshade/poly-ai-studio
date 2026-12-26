"""What a project is made of."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]
Strength = Annotated[float, Field(ge=-2, le=2)]


class Settings(BaseModel):
    """How a face is put into a video. Everything has a default that suits most."""

    # Where and whose
    start: float = Field(0.0, ge=0, description="Where the face begins to change, in seconds. What is before that stays as it is")
    end: float | None = Field(None, gt=0, description="Where that ends. Empty: at the end of the video")
    person: Literal["largest", "left", "right"] = Field("largest", description="Whose face it is, if there are several and you didn't point at one (PUT /person)")

    # What is made anew
    area: Literal["face", "head"] = Field("face", description="face: up to the hairline. head: with the hair, which is then that of the picture")
    margin: float = Field(0.08, ge=0, le=0.5, description="How far that reaches beyond the face, as a share of the head's height")
    colour: bool = Field(True, description="Match the colours of the new face with what is around it")
    expressions: bool = Field(True, description="Follow the expression in the video. Off: the face only turns with the head, for videos in which the face is too broken to follow")
    smooth: float = Field(0.3, ge=0, le=0.95, description="Takes shaking out of the movement")
    relight: bool = Field(True, description="Give the face the light of the video")
    relight_strength: float = Field(1.0, ge=0, le=2)

    # How
    prompt: Long = Field("", description="What the person looks like, such as glasses or a beard. The picture says most")
    resolution: Literal["480p", "720p"] = Field("480p", description="How large the face is made before it is put into the video: 624 or 960 pixels. 720p is for close-ups, and takes about three times as long")
    share: float = Field(0.45, ge=0.2, le=0.8, description="How much of that the head fills. Higher: more detail. Lower: the model sees more of what is around it")
    fast: bool = Field(True, description="6 steps instead of 20")
    steps: int | None = Field(None, ge=1, le=60, description="Empty: 6 in fast mode, 20 otherwise")
    guidance: float = Field(1.0, ge=1, le=10, description="Over 1, the prompt is followed more strictly and it takes twice as long. Not for fast mode")
    negative_prompt: Long = Field("", description="What to avoid. Only used with guidance over 1")
    segment_frames: int = Field(77, ge=17, le=121, description="How many frames are made at once. Fewer need less GPU memory")
    context_frames: Literal[1, 5] = Field(1, description="How many frames a part takes over from the one before. 5 joins fast movements better")
    model: str = Field("", max_length=80, description="A model from /api/wan/models. Empty: its default")
    loras: dict[str, Strength] = Field({}, description="LoRAs from /api/wan/loras and their strengths, such as one of the person")
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description="Empty: a random one each time")


class NewProject(BaseModel):
    name: Name = "New video"
    settings: Settings = Settings()


class ChangeProject(BaseModel):
    name: Name | None = None
    face: str | None = Field(None, description="The ID of the face to use, from the project's faces")
    settings: dict | None = Field(None, description="Only those that change; see Settings")


class Find(BaseModel):
    at: float = Field(0.0, ge=0, description="The moment of the video to look at, in seconds")
    wait: bool = Field(False, description="Answer when it is done")


class Spot(BaseModel):
    x: float = Field(ge=0, le=1, description="Where the head is, as a share of the width")
    y: float = Field(ge=0, le=1, description="As a share of the height")
    at: float = Field(0.0, ge=0, description="When it is there, in seconds of the video. Best a moment in the part that is changed")


class FromVideo(BaseModel):
    index: int = Field(0, ge=0, description="Which one of the project's people.faces")


class MakeFace(BaseModel):
    prompt: Long = Field(min_length=1, description="With a face: what to change. Without one: what the person looks like")
    face: str | None = Field(None, description="The ID of the face to change. It stays, and the new one is added")
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description="Empty: a random one")
    wait: bool = Field(False, description="Answer when it is done")


class Try(BaseModel):
    at: float = Field(0.0, ge=0, description="Where to start, in seconds of the video")
    seconds: float = Field(2.0, ge=0.5, le=10)
    wait: bool = Field(False, description="Answer when it is done")


class Start(BaseModel):
    wait: bool = Field(False, description="Answer when it is done")
