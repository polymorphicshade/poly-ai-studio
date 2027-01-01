"""What an assistant is."""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from poly_character.models import CharacterFile, Emotion, SavedMemory, Voice

Effort = Literal["off", "low", "high", "xhigh"]


class Profile(BaseModel):
    """Everything but the name is optional."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    tagline: str = Field("", max_length=200, description="A few words shown under the name")
    instructions: str = Field("", max_length=20000, description="What the assistant is there for, and rules for its answers, e.g. 'You help the "
                                                                "users of a cooking app. Give amounts in grams.' They count more than the personality")
    personality: str = Field("", max_length=8000, description="What it is like, which shows in how it says things")
    backstory: str = Field("", max_length=16000)
    temperament: dict[Emotion, Annotated[int, Field(ge=0, le=100)]] = Field(
        default_factory=dict, description="The moods the assistant leans towards, from 0 to 100, in its words and in its voice", examples=[{"joy": 40, "sarcasm": 20}])
    voice: Optional[Voice] = None
    greeting: str = Field("", max_length=4000, description="The assistant's first message in every new chat")
    model: str = Field("", max_length=500, description="The chat model that answers: a Hugging Face repo (owner/name or owner/name:QUANT), the address of one "
                                                       "of its files, or a file in CHAT_MODELS_DIR. GET /api/qwen-chat/models lists those on the disk. Empty: "
                                                       "the one Qwen Chat uses")
    effort: Effort = Field("high", description="How much the model thinks before it answers, unless a message says something else. `off` is the fastest")
    tools: bool = Field(True, description="Let the assistant search the web, read web pages, calculate, and use AI Studio, such as the notebook, unless a message says something else. "
                                          "GET /api/qwen-chat/tools lists what there is")
    remembers: bool = Field(True, description="Notes what you tell it about yourself, and knows it in every chat. Off: it only knows the memories it has")

    @field_validator("name", "tagline", "instructions", "personality", "backstory", "greeting", "model", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("temperament")
    @classmethod
    def _leanings(cls, value):
        """Only those there are. Leaning towards no mood means nothing."""
        return {mood: weight for mood, weight in value.items() if weight and mood != "neutral"}


class AssistantFile(Profile):
    """An assistant to keep: the profile, the picture and the memories. The voice is only named, because its file belongs to the speech service.
    Chats are not part of it."""

    type: Literal["assistant"]
    version: Literal[1] = 1
    avatar: str = Field("", description="The picture, in Base64")
    memories: list[SavedMemory] = []

    @property
    def profile(self) -> Profile:
        return Profile(**self.model_dump(include=set(Profile.model_fields)))


def from_character(file: CharacterFile) -> AssistantFile:
    """A character that works from now on. Its system message is for role-playing, so that stays behind."""
    same = {"name", "tagline", "personality", "backstory", "temperament", "voice", "model", "avatar", "memories"}
    return AssistantFile(type="assistant", tools=file.agent, **file.model_dump(include=same))
