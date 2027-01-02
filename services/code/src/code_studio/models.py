from __future__ import annotations

import re
from typing import Annotated, Literal
from urllib.parse import unquote

from pydantic import BaseModel, Field, StringConstraints, model_validator

Cli = Literal["claude", "opencode", "shell"]
Provider = Literal["own", "local", "anthropic", "openrouter"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
# Of folders: the same on every system, and nothing that leads out of the one they are in.
Folder = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,59}$")]
Repository = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^((https?|ssh|git)://[^\s-]\S*|[\w.-]+@[\w.-]+:\S+)?$")]
Line = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
Model = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500, pattern=r"^[^\x00-\x1f\x7f]*$")]
# The Godot and the Reverse Engineer service make these folders, and name them like this.
Project = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,59}$")]
KEYS = ("Enter", "Escape", "Tab", "BTab", "Up", "Down", "Left", "Right", "PageUp", "PageDown", "Space", "BSpace", "C-c", "C-d", "C-l")


class Setup(BaseModel):
    """How an agent is started."""
    cli: Cli = Field("claude", description="claude: Claude Code, opencode: OpenCode, shell: only a shell")
    provider: Provider = Field("local", description="Where its model comes from. local: Qwen Chat. anthropic and openrouter: with the key in AI Studio's "
                                                    "settings, which the agent doesn't get to see. own: sign in inside of it")
    model: Model = Field("", description="The provider's name of the model. Needed for openrouter; empty: the usual one. For local: anything that `CHAT_MODEL` "
                                         "can be, or a `model` from `GET /api/qwen-chat/models`")
    context: int | None = Field(None, ge=1000, le=10_000_000, description="How much that model can hold, in tokens, if it is known")
    auto_approve: bool = Field(False, description="Let it do everything without asking. It can only reach its own two folders, and the internet")
    offline: bool = Field(False, description="Keep it away from the internet and the local network: it can only ask its model. Not for provider own, which has to sign in")
    git_name: Line = Field("", description="The author of its commits")
    git_email: Line = Field("", description="The address of that author")

    @model_validator(mode="after")
    def _model(self):
        if self.cli != "shell" and self.provider == "openrouter" and not self.model:
            raise ValueError("Choose one of OpenRouter's models")
        if self.cli != "shell" and self.provider == "own" and self.offline:
            raise ValueError("An agent that signs in by itself needs the network")
        return self


class NewInstance(Setup):
    name: Name
    work: Folder | None = Field(None, description="The folder with its work, in work/. Instances with the same one work on the same files. Empty: one named after it")
    home: Folder = Field("default", description="The folder with its settings, sign-ins, skills and conversations, in homes/. Can be shared too")
    clone: Repository = Field("", description="A Git repository to start with, if the work folder is empty")
    game: Project | None = Field(None, description="For the Godot service: work on this game of its, with Godot at hand, instead of in a folder of work/")
    reverse: Project | None = Field(None, description="For the Reverse Engineer service: work on this project of its, with REA and Ghidra at hand")
    prompt: str = Field("", max_length=40_000, description="What to begin with. Counts until there is a conversation in that folder")
    start: bool = True

    @model_validator(mode="after")
    def _folder(self):
        if self.game and self.reverse:
            raise ValueError("Choose either a game or a project")
        if (self.game or self.reverse) and (self.work or self.clone):
            raise ValueError("A game and a project have their own folder")
        return self


class ChangeInstance(BaseModel):
    """What is left out stays. The agent sees a change when it is started again."""
    name: Name | None = None
    setup: Setup | None = None


class Input(BaseModel):
    text: str = Field("", max_length=50_000)
    enter: bool = Field(True, description="Press Enter after the text")
    key: Literal[KEYS] | None = Field(None, description="Press this key instead")
    attachments: list[str] = Field([], max_length=100, description="Names of files that were attached before. The agent is told where they are, after the text")


def short_name(model: str) -> str:
    """Of a local model, which can be the address of a file."""
    return unquote(model).rstrip("/").rpartition("/")[2].removesuffix(".gguf") or "Qwen Chat"


def folder_name(name: str) -> str:
    """A folder for something that people named."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "work"
