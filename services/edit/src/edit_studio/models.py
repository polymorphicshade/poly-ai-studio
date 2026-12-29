"""What requests look like, and a project's timeline."""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Id = Annotated[str, StringConstraints(pattern=r"^[\w-]{1,40}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
QualityName = Literal["draft", "fast", "best"]
HOUR = 3600.0


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Part(Strict):
    """A part of a file, in its own seconds."""
    id: Id
    media: Id
    start: float = Field(0, ge=0, le=24 * HOUR)
    end: float = Field(..., gt=0, le=24 * HOUR)

    @model_validator(mode="after")
    def _in_order(self):
        if self.end - self.start < 0.01:
            raise ValueError("the end has to come after the start")
        return self


class Clip(Part):
    """A part of a video, or a picture. Clips follow each other without gaps, in the order of the list."""
    speed: float = Field(1, ge=0.25, le=4, description="0.5 takes twice as long")
    volume: float = Field(1, ge=0, le=2)
    smooth: bool = Field(False, description="Make up the frames that are missing, for slow motion and for changed clips, which have 16 or 24 frames per second. "
                                            "Only in the exported video")
    transition: Literal["cut", "fade", "black", "wipe", "slide"] = Field("cut", description="How the clip before goes over into this one. The first one fades in from black")
    seconds: float = Field(0.5, ge=0.1, le=5, description="How long the transition takes, at most half of either clip. The two overlap in the meantime")


class Title(Strict):
    id: Id
    text: str = Field(..., min_length=1, max_length=500)
    at: float = Field(0, ge=0, le=24 * HOUR)
    seconds: float = Field(3, ge=0.1, le=HOUR)
    position: Literal["top", "middle", "bottom"] = "bottom"
    size: float = Field(8, ge=2, le=30, description="Of the letters, in percent of the shorter side of the picture")
    colour: str = Field("#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    style: Literal["shadow", "box", "plain"] = "shadow"


class Sound(Part):
    """Music or a voice under the clips. It is cut off where they end."""
    at: float = Field(0, ge=0, le=24 * HOUR)
    volume: float = Field(1, ge=0, le=2)
    fade_in: float = Field(0, ge=0, le=60)
    fade_out: float = Field(0, ge=0, le=60)


class Timeline(Strict):
    clips: list[Clip] = Field([], max_length=300)
    titles: list[Title] = Field([], max_length=200)
    sounds: list[Sound] = Field([], max_length=100)
    shape: Literal["auto", "16:9", "9:16", "1:1", "4:3", "4:5"] = Field("auto", description="auto: that of the first clip")
    fit: Literal["contain", "cover"] = Field("contain", description="What happens to clips of another shape. contain: black bars, cover: their edges are cut off")
    fps: Optional[Literal[24, 25, 30, 50, 60]] = Field(None, description="Frames per second. null: those of the first video")
    ending: float = Field(0, ge=0, le=10, description="Seconds in which the end fades to black, at most the length of the last clip")

    @model_validator(mode="after")
    def _one_of_each(self):
        ids = [x.id for x in (*self.clips, *self.titles, *self.sounds)]
        if len(ids) != len(set(ids)):
            raise ValueError("two things on the timeline have the same id")
        return self


class NewProject(Strict):
    name: Name


class ChangeProject(Strict):
    name: Name


class Change(Strict):
    """What is to be different in a part of a video."""
    media: Id = Field(..., description="The video")
    start: float = Field(0, ge=0, le=24 * HOUR, description="Where the part begins in it")
    seconds: float = Field(..., gt=0, le=6, description="How long the part is. With 16 frames per second, up to 5.06, and with 24, up to 3.37")
    prompt: str = Field(..., min_length=1, max_length=4000, description="What is to change, and what stays: \"Make it snow. The people and the street stay as they are.\"")
    references: list[Id] = Field([], max_length=4, description="Pictures of the project to go by: a person, a thing, clothes, a place or a style")
    quality: QualityName = "fast"
    size: Literal[640, 848] = Field(848, description="The longer side of the picture that the model works on. 640 takes about half as long")
    fps: Literal[16, 24] = Field(16, description="Frames per second. The model was made for 16. 24 moves more smoothly")
    seed: Optional[int] = Field(None, ge=0, le=2**31 - 1)
    steps: Optional[int] = Field(None, ge=1, le=60, description="null: as many as suit the quality")
    strength: float = Field(4, ge=1, le=10, description="How closely it follows the words. Not for the quality fast")
    reference_strength: float = Field(4.5, ge=1, le=10, description="How closely it follows the pictures. Not for the quality fast")
    refine: bool = Field(True, description="With I2VT, an addition to the model that is better with movement, expressions and light. Not for the quality fast")
    trial: bool = Field(False, description="Only the first two seconds of the part, to see how it looks")
    clip: Optional[Id] = Field(None, description="The clip on the timeline that this is for, only to remember it")
    wait: bool = Field(False, description="Answer when it is done")


class Improve(Strict):
    media: Id
    start: float = Field(0, ge=0, le=24 * HOUR)
    seconds: float = Field(..., gt=0, le=6)
    prompt: str = Field(..., min_length=1, max_length=4000)
    references: list[Id] = Field([], max_length=4)


class Export(Strict):
    height: Optional[Literal[480, 720, 1080, 1440, 2160]] = Field(None, description="The shorter side in pixels. null: that of the first clip")
    quality: Literal["high", "medium", "small"] = "high"
    wait: bool = Field(False, description="Answer when it is done")
