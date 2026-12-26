"""What a project is made of."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints

MIN_FRAMES, MAX_FRAMES = 2, 10  # what Framepack's sequences take
FRAMES_PER_SECTION = 36  # Framepack makes videos in sections of 1.2 seconds
SECTION = FRAMES_PER_SECTION / 30
MAX_SPEED = 4.0
ASPECTS = {"16:9": 16 / 9, "9:16": 9 / 16, "4:3": 4 / 3, "3:4": 3 / 4, "1:1": 1.0}

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class Settings(BaseModel):
    """How a project is made. Everything has a default that suits most."""

    # The motion
    retarget: Literal["off", "fit", "bones"] = Field("bones", description="off: the poses as in the video. fit: as large as the character. bones: also with its proportions")
    keep_inside: bool = Field(True, description="Make the figure smaller if it would leave the picture in one of the key poses")
    hands: bool = Field(True, description="Follow the fingers too")
    face: bool = Field(False, description="Follow the face too. The character can get the face shape of the person in the video")
    loop: bool = Field(False, description="End where it starts, for movements that are repeated, such as a walk")

    # With a picture of the face
    face_again: bool = Field(True, description="With a face picture: give each key picture that face in a step of its own, after it is drawn. Otherwise the picture is only shown while it is drawn")
    face_hair: bool = Field(False, description="With face_again: take the hair of the face picture too")
    face_video: bool = Field(False, description="With a face picture: show it to Framepack as well, for the frames between the key pictures")

    # The key pictures, from Qwen Image
    aspect: Literal["avatar", "video", "16:9", "9:16", "4:3", "3:4", "1:1"] = Field("avatar", description="The shape of the pictures and the video")
    description: Long = Field("", description="What the character looks like, or what else is in the picture. The avatar itself says most")
    background: Literal["avatar", "plain", "described"] = Field("avatar", description="avatar: that of the avatar. plain: one colour, for sprites. described: what background_text says")
    background_text: Long = Field("", description="plain: the colour (light grey if empty). described: the place")
    picture_size: Literal[768, 1024, 1328] = Field(1024, description="The side of a square with as many pixels")
    strength: float = Field(0.8, ge=0, le=1.5, description="How strictly the pictures follow the poses. Lower keeps more of the avatar's own pose and build")
    consistent: bool = Field(True, description="Show the first key picture to the others, so that background, light and clothes stay the same")
    picture_steps: int | None = Field(None, ge=1, le=100, description="Empty: Qwen Image's own default")
    picture_cfg: float = Field(1.0, ge=1, le=10, description="Over 1, the prompt is followed more strictly and it takes twice as long")
    negative_prompt: Long = Field("", description="What to avoid in the pictures. Only used with picture_cfg over 1")
    picture_model: str = Field("", max_length=80, description="A model from /api/qwen-image/models. Empty: its default")
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description="Empty: a random one, which the project keeps")

    # The video, from Framepack
    prompt: Long = Field("", description="What happens in the video. Empty: a general one")
    timing: Literal["video", "even"] = Field("video", description="video: the poses come as fast after each other as in the video. even: every part is part_seconds long")
    speed: float = Field(1.0, ge=0.25, le=4, description="With timing video: 2 is twice as fast as the video")
    part_seconds: float = Field(1.2, ge=1, le=30, description="With timing even: the length of the part between two poses")
    interpolation: Literal["none", "2x", "4x"] = Field("none", description="More frames per second, computed from those there are")
    video_size: int = Field(640, ge=256, le=768, description="The average of width and height")
    hold: float = Field(1.0, ge=0.05, le=1, description="How strongly the video is drawn to each key picture")
    chain: bool = Field(True, description="Start each part from the last frame made. No jumps, but a key picture isn't hit exactly")
    video_steps: int | None = Field(None, ge=1, le=100, description="Empty: Framepack's own default")


class NewProject(BaseModel):
    name: Name = "New animation"
    settings: Settings = Settings()


class ChangeProject(BaseModel):
    name: Name | None = None
    settings: dict | None = Field(None, description="Only those that change; see Settings")


class PickFrames(BaseModel):
    """One of ``times``, ``count`` and ``every``. Frames that were there and are chosen again keep their pose and picture."""

    times: list[float] | None = Field(None, max_length=MAX_FRAMES, description="Exactly these, in seconds")
    count: int | None = Field(None, ge=MIN_FRAMES, le=MAX_FRAMES, description="This many, evenly over the part between start and end")
    every: float | None = Field(None, gt=0, description="One every so many seconds")
    start: float = Field(0.0, ge=0)
    end: float | None = Field(None, gt=0, description="Empty: the end of the video")
    add: bool = Field(False, description="Keep the frames there are, too")


class ChangeFrame(BaseModel):
    prompt: Long = Field(description="What happens from here to the next pose, instead of the project's prompt")


class Start(BaseModel):
    until: Literal["poses", "pictures", "video"] = Field("video", description="The last step to do. The steps before it are done if something of them is missing or out of date")
    again: bool = Field(False, description="Make all key pictures again, except those you gave. A video is always made anew")
    wait: bool = Field(False, description="Answer when it is done")


class Redo(BaseModel):
    seed: int | None = Field(None, ge=0, le=2**31 - 1, description="Empty: a new random one")
    wait: bool = Field(False, description="Answer when it is done")


Point = Annotated[list[float], Field(min_length=2, max_length=2)]


class Person(BaseModel):
    """A skeleton, as /api/qwen-image/controlnet/detect finds it. Points are [x, y] from 0 to 1, or null if they can't be seen."""

    body: list[Point | None] = Field(min_length=18, max_length=18, description="Nose, neck, right shoulder, elbow and wrist, left shoulder, elbow and wrist, right hip, knee and ankle, left hip, knee and ankle, right eye, left eye, right ear, left ear")
    left_hand: list[Point | None] | None = Field(None, min_length=21, max_length=21)
    right_hand: list[Point | None] | None = Field(None, min_length=21, max_length=21)
    face: list[Point | None] | None = Field(None, min_length=68, max_length=68)
