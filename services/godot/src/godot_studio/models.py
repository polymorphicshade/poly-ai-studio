from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60, pattern=r"^[^\x00-\x1f\x7f]*$")]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20_000)]
Platform = Literal["web", "windows", "linux", "macos"]
PLATFORMS: dict[str, str] = {"web": "Web page", "windows": "Windows", "linux": "Linux", "macos": "macOS"}


class NewGame(BaseModel):
    name: Name
    description: Text = Field("", description="What kind of game it is. The agent begins with this")
    agent: dict[str, Any] | None = Field(None, description="Who writes it: cli, provider, model and so on, as in POST /api/code/instances. Empty: nobody yet")
    start: bool = Field(True, description="Let the agent begin at once. false: to give it files first, with POST /api/code/instances/{agent}/attachments and then …/start")
    assets: dict[str, Any] | None = Field(None, description="Who builds its 3D models and makes its pixel art: the settings of a project in the Blender or the Pixel Art service, which are the same. Empty: the agent's provider, if they have it")


class ChangeGame(BaseModel):
    """What is left out stays."""
    name: Name | None = None
    assets: dict[str, Any] | None = Field(None, description="Who builds its 3D models and makes its pixel art from now on")


class NewVersion(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = Field("", description="What is new in it")


class NewModel(BaseModel):
    name: Name = Field(description="What it is. With the name of one that is there, that one is changed")
    description: Text = Field("", description="What it should look like, or what should be different")
    project: str | None = Field(None, pattern=r"^[a-z0-9-]{1,60}$", description="Instead of a description: the ID of a project in the Blender service, to take its model over")

    @model_validator(mode="after")
    def _one(self):
        if bool(self.description) == bool(self.project):
            raise ValueError("Give either a description or a project")
        return self


class NewSprite(BaseModel):
    name: Name = Field(description="What it is. With the name of one that is there, that one is changed")
    description: Text = Field("", description="What it should look like and how large it is, or what should be different. Can be several things that belong together")
    like: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = Field("", description="The name of another one of this game to start from, for the same character in another picture or animation")
    picture: str | None = Field(None, pattern=r"^\d{1,9}\.\d{1,4}$", description="Instead of a description: something that was made in the Pixel Art service, by its name there, such as 12.1")

    @model_validator(mode="after")
    def _one(self):
        if bool(self.description) == bool(self.picture):
            raise ValueError("Give either a description or a picture")
        return self


class NewBuild(BaseModel):
    platform: Platform = "web"
    version: str = Field("", max_length=64, description="A version's ID. Empty: the game as it is now")


class NewLink(BaseModel):
    build: str = Field(max_length=64, description="The ID of a build for browsers")


def slug(name: str, otherwise: str = "game") -> str:
    """For files and folders."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or otherwise
