"""What a character is, and how one says something."""

from __future__ import annotations

from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

# The moods Qwen TTS can act out. Chatterbox gets the nearest of its presets.
Emotion = Literal["neutral", "joy", "excitement", "tenderness", "calm", "sadness", "anger", "fear", "panic",
                  "surprise", "incredulity", "disgust", "sarcasm", "nervousness", "pride"]
Intensity = Literal["slight", "moderate", "strong", "extreme"]
Delivery = Literal["normal", "whisper", "soft", "breathy", "loud", "shouting", "crying", "laughing", "trembling"]
Pace = Literal["very_slow", "slow", "normal", "fast", "very_fast"]

YOU = "user"      # the key of what you do, next to the ids of the characters
NARRATOR = "narrator"  # who tells what happens, without being in the chat
DIRECTOR = "director"  # who reads what you want to happen in a story. The characters don't
MOST_IN_CHAT = 8  # characters
MOST_MESSAGES = 100  # of a story
Action = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Context = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class Manner(BaseModel):
    """How something is said."""

    emotion: Emotion = "neutral"
    intensity: Intensity = "moderate"
    delivery: Delivery = "normal"
    pace: Pace = "normal"
    direction: str = Field("", max_length=400, description="How to say it, in plain words, as you would tell an actor. Only qwen-tts follows it")
    pause: float = Field(0, ge=0, le=5, description="Seconds of silence before it")
    undertone: Emotion = Field("neutral", description="A second mood that shines through, from the character's temperament. neutral: none")
    undertone_intensity: Literal["slight", "moderate", "strong"] = "slight"

    @property
    def plain(self) -> bool:
        """Nothing for a voice to act out."""
        return self.emotion == self.undertone == "neutral" and self.delivery == "normal" and self.pace == "normal" and not self.direction


class Part(Manner):
    """A stretch of a reply that is said in one way. A new one starts where the tone changes, or after a pause."""

    text: str = Field(min_length=1, max_length=8000)


class ToolUse(BaseModel):
    """A tool that the character used on the way to a reply."""

    name: str
    arguments: str = Field("", description="JSON, as the model wrote it")
    result: str = ""
    error: bool = False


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
    temperament: dict[Emotion, Annotated[int, Field(ge=0, le=100)]] = Field(
        default_factory=dict, description="The moods the character leans towards, from 0 to 100. It colours every reply, in the words and in the voice, "
                                          "whatever the character feels at that moment", examples=[{"sarcasm": 70, "pride": 30}])
    voice: Optional[Voice] = None
    model: str = Field("", max_length=500, description="The chat model that plays the character: a Hugging Face repo (owner/name or owner/name:QUANT), the "
                                                       "address of one of its files, or a file in CHAT_MODELS_DIR. GET /api/qwen-chat/models lists those on the "
                                                       "disk. Empty: the one Qwen Chat uses")
    system_message: str = Field("", max_length=30000, description="What the chat model is told before the conversation, instead of the one for all characters. "
                                                                  "`{name}`, `{personality}`, `{memories}` and so on are filled in; what has no place in it isn't "
                                                                  "sent. GET /api/system-message has the shared one and all the places. Empty: the shared one")
    agent: bool = Field(False, description="Let the character use all the tools that Qwen Chat has, such as searching the web, reading web pages, "
                                           "calculating, and using AI Studio, e.g. the notebook. GET /api/qwen-chat/tools lists them")

    @field_validator("name", "tagline", "personality", "backstory", "model", "system_message", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("temperament")
    @classmethod
    def _leanings(cls, value):
        """Only those there are. Leaning towards no mood means nothing."""
        return {mood: weight for mood, weight in value.items() if weight and mood != "neutral"}


class Me(BaseModel):
    """You, in every chat."""

    model_config = ConfigDict(extra="forbid")
    voice: Optional[Voice] = Field(None, description="Speaks your own messages")
    speak: bool = Field(False, description="Record your messages when you send them, before the character answers. Otherwise only those you ask for")


class Scene(BaseModel):
    """What one chat is about, and what the character does with what it learns there. The same character can be in many. All of it is optional."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field("", max_length=80, description="The name of the chat, for you. The character doesn't see it")
    style: str = Field("", max_length=4000, description="How the character talks")
    situation: str = Field("", max_length=8000, description="Where the two are and what is going on")
    user: str = Field("", max_length=4000, description="Who you are to the character")
    greeting: str = Field("", max_length=4000, description="The character's first message")
    learns: Literal["character", "chat"] = Field("character", description="Whose memory gets what the character learns in this chat: its own, which it "
                                                                          "has in every chat, or this chat's, which goes when the chat is deleted")

    @field_validator("title", "style", "situation", "user", "greeting", mode="before")
    @classmethod
    def _strip(cls, value):
        return value.strip() if isinstance(value, str) else value


class NewCharacter(Profile):
    chat: Scene = Field(default_factory=Scene, description="The character's first chat")

    @property
    def profile(self) -> Profile:
        return Profile(**self.model_dump(exclude={"chat"}))


class NewChat(Scene):
    characters: Optional[list[str]] = Field(None, min_length=1, max_length=MOST_IN_CHAT, description="The ids of all characters in the chat. The first one "
                                            "says the first message. Left out: a new chat has the one character, and a chat that there is keeps those it has")

    @property
    def scene(self) -> Scene:
        return Scene(**self.model_dump(exclude={"characters"}))


# ------------------------------------------------------------------ files


class SavedMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    learned: bool = Field(False, description="The character noted it itself, and may correct it")


class CharacterFile(Profile):
    """A character to keep: the profile, the picture and the memories it has in every chat. The voice is only named, because its file belongs to the
    speech service. Chats are not part of it."""

    type: Literal["character"]
    version: Literal[1] = 1
    avatar: str = Field("", description="The picture, in Base64")
    memories: list[SavedMemory] = []

    @property
    def profile(self) -> Profile:
        return Profile(**self.model_dump(include=set(Profile.model_fields)))


class Cast(BaseModel):
    """Someone in a scenario, who is looked for by the id, and then by the name."""

    model_config = ConfigDict(extra="forbid")
    id: str = ""
    name: str = Field(min_length=1, max_length=80)
    action: Action = Field("", description="What the character is doing at the start")
    memories: list[SavedMemory] = Field([], description="What the character only knows in this chat")


class ScenarioFile(Scene):
    """The settings of a chat to keep: the scene, who is in it, what is happening and what everyone is doing. The characters are only named: they have files of their own.
    Messages, and what was learned from them, are not part of it."""

    type: Literal["scenario"]
    version: Literal[1] = 1
    context: Context = Field("", description="What is happening at the start")
    action: Action = Field("", description="What you are doing at the start")
    characters: list[Cast] = Field(min_length=1, max_length=MOST_IN_CHAT)

    @property
    def scene(self) -> Scene:
        return Scene(**self.model_dump(include=set(Scene.model_fields)))
