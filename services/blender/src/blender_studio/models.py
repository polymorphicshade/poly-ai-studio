from __future__ import annotations

import re
from typing import Annotated, Any, Literal
from urllib.parse import unquote

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Provider = Literal["local", "anthropic", "openrouter"]


class Settings(BaseModel):
    """Who does the work."""
    model_config = ConfigDict(extra="forbid")

    provider: Provider = Field("local", description="local: Qwen Chat. anthropic and openrouter: with the key in AI Studio's settings")
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = Field("", description="The provider's name of the model. Needed for openrouter; empty: the usual one. For local: "
                                                                                                           "anything that `CHAT_MODEL` can be, or a `model` from `GET /api/qwen-chat/models`")
    effort: Literal["low", "medium", "high", "xhigh", "max"] = Field("medium", description="How much the model thinks. Not passed on to openrouter")
    sees: bool = Field(True, description="Whether the model can see pictures. If not, it works from the numbers in the scene only")
    steps: int = Field(40, ge=1, le=200, description="After how many answers of the model a request ends, finished or not")

    @model_validator(mode="after")
    def _model(self):
        if self.provider == "openrouter" and not self.model:
            raise ValueError("Choose one of OpenRouter's models")
        return self

    @property
    def who(self) -> str:
        """A short name for the model."""
        if self.provider == "local":  # it can be the address of a file
            return unquote(self.model).rstrip("/").rpartition("/")[2].removesuffix(".gguf") or "Qwen Chat"
        return self.model or "Anthropic"


class NewProject(BaseModel):
    name: Name
    settings: Settings = Field(default_factory=Settings)


class ChangeProject(BaseModel):
    """What is left out stays."""
    name: Name | None = None
    settings: dict[str, Any] | None = Field(None, description="Only the settings that change")


def slug(name: str, otherwise: str = "scene") -> str:
    """For files and folders."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40].strip("-") or otherwise
