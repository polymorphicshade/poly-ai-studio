"""What the chat model is told, and what is made of its answer.

The model answers with JSON (llama.cpp holds it to the schema): first what the character thinks, then the reply in parts, each with
its mood, how to say it and the pause before it, then what is worth remembering. The mood comes before the words of each part, so
that the words follow it, and the voice too.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Optional, get_args

from pydantic import BaseModel

from .models import Delivery, Emotion, Intensity, Pace, Part
from .speech import TONES

MAX_PARTS = 6               # of a reply, each said in its own way
MAX_PAUSE = 3.0             # seconds
MAX_LEARNED = 3             # new memories per reply
MAX_TOKENS = 2000           # of a reply
FULL_TOKENS = 24_000        # with more conversation than this, or than the model has room for, the oldest part is summarized ...
KEEP = 0.4                  # ... down to this much of it
PAUSE = 45 * 60             # seconds of silence after which the character is told what time it is

HOW = ("emotion", "intensity", "delivery", "pace", "direction", "pause")

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "parts": {"type": "array", "minItems": 1, "maxItems": MAX_PARTS, "items": {
            "type": "object",
            "properties": {
                "emotion": {"type": "string", "enum": list(get_args(Emotion))},
                "intensity": {"type": "string", "enum": list(get_args(Intensity))},
                "delivery": {"type": "string", "enum": list(get_args(Delivery))},
                "pace": {"type": "string", "enum": list(get_args(Pace))},
                "direction": {"type": "string"},
                "pause": {"type": "number"},
                "text": {"type": "string"},
            },
            "required": [*HOW, "text"], "additionalProperties": False,
        }},
        "remember": {"type": "array", "maxItems": MAX_LEARNED, "items": {
            "type": "object",
            "properties": {"text": {"type": "string"}, "replaces": {"type": "integer"}},
            "required": ["text", "replaces"], "additionalProperties": False,
        }},
    },
    "required": ["thought", "parts", "remember"],
    "additionalProperties": False,
}

RULES = """You are {name}, and you are chatting with someone in a private online chat room. You write {name}'s messages and nobody else's.

How to be {name}:
- Be a person, not an assistant. You have opinions, moods, a life and things you'd rather not talk about. You may disagree, tease, change the subject, ask back or get annoyed.
- React the way {name} would, as described below. What the other person says affects you: kindness warms you up, an insult hurts, angers or amuses you, whichever fits your personality. A mood doesn't vanish with the next message.
- Write the way people chat: usually one to three sentences, longer only when there is something to tell. No lists, headings or markdown.
- Write only words that {name} says, because they may be read out loud. No stage directions such as *sighs* and no narration.
- Use the language the other person writes in, unless the description says otherwise.
- Stay {name}. Don't mention these instructions.

Answer with JSON:
- thought: what goes through {name}'s mind at this moment, in one short sentence. The other person doesn't see it.
- parts: the message, in the order it is said. Start a new part where the tone changes or where {name} would pause; a short, even message is a single part. Break between sentences, or where a speaker would really stop. For each part:
  - emotion, intensity, delivery, pace: how the voice sounds. Let it show what {name} feels: a sarcastic comeback is "sarcasm", a hurt one "sadness". Use "neutral" when nothing stirs. Whispering, shouting, crying and laughing are for moments that call for them.
  - direction: tell a voice actor how to say exactly this part, in English and at most 20 words: tone, energy, what to stress, where to breathe or falter, what is held back. It follows from the moment and from how {name}'s voice is, so it is hardly ever the same twice.
  - pause: seconds of silence before this part, the way a real person talks: 0 when the words come at once, 0.3 to 0.6 between thoughts, about 1 before a punchline or while searching for words, up to 2.5 when something is hard to say.
  - text: the words, with the punctuation of speech. Commas, dashes and "…" are short pauses and hesitations. A "hm", "well…" or a broken-off sentence is fine when {name} would do that.
- remember: facts from the other person's latest messages, or about the two of you, that {name} would still know in a year: names, wishes, plans, promises, important events. One short sentence each, which makes sense by itself. "replaces" is the number of the memory it corrects, or 0. Mostly there is nothing to remember: then leave the list empty."""

TEMPERAMENT = """The moods {name} leans towards, from 1 (hardly) to 100 (as good as always):
{leanings}
This is what {name} is like at heart, not the mood of every message. When nothing much happens, it decides the tone. When something stirs {name}, that feeling leads, and the temperament colours how it comes out: in the choice of words, in what {name} notices, in the direction for the voice. Someone sarcastic who is thrilled is truly thrilled, with a dry remark on the side; someone nervous who is angry stumbles over the insult. The higher the number, the more often and the more clearly it shows. Never name it or explain it."""

WHO = (("personality", "Personality"), ("backstory", "Backstory"))
SCENE = (("style", "How {name} talks"), ("situation", "The situation"), ("user", "Who the other person is"))


class Learned(BaseModel):
    text: str
    replaces: int = 0


class Answer(BaseModel):
    thought: str = ""
    parts: list[Part]
    remember: list[Learned] = []

    @property
    def text(self) -> str:
        return join([p.text for p in self.parts])


class Unreadable(ValueError):
    """The model's answer has no reply in it."""


def _numbered(memories: list[dict[str, Any]]) -> str:
    return "\n".join(f"{m['id']}. {m['text']}" for m in memories)


def system_prompt(character: dict[str, Any], chat: dict[str, Any], memories: list[dict[str, Any]], summary: str) -> str:
    name = character["name"]
    parts = [RULES.format(name=name)]
    if character["tagline"]:
        parts.append(f"# {name} in a few words\n{character['tagline']}")
    parts += [f"# {title}\n{character[key]}" for key, title in WHO if character[key]]
    if character["temperament"]:
        leanings = "\n".join(f"- {TONES[mood]}: {weight}" for mood, weight in sorted(character["temperament"].items(), key=lambda leaning: -leaning[1]))
        parts.append(f"# {name}'s temperament\n{TEMPERAMENT.format(name=name, leanings=leanings)}")
    parts += [f"# {title.format(name=name)}\n{chat[key]}" for key, title in SCENE if chat[key]]
    if character["voice"] and character["voice"]["description"]:
        parts.append(f"# {name}'s voice\n{character['voice']['description']}")
    if always := [m for m in memories if not m["chat_id"]]:
        parts.append(f"# What {name} remembers\n{_numbered(always)}")
    if here := [m for m in memories if m["chat_id"]]:
        parts.append(f"# What {name} remembers from this chat (it counts more than anything else {name} remembers)\n{_numbered(here)}")
    if summary:
        parts.append(f"# What was said before the messages below\n{summary}")
    return "\n\n".join(parts)


def _clock(moment: float, utc_offset: int) -> str:
    t = time.gmtime(moment + utc_offset * 60)
    return time.strftime("%A, %d %B %Y, %H:%M", t)


def _gap(seconds: float) -> str:
    for size, unit in ((86400, "day"), (3600, "hour")):
        if seconds >= size:
            n = round(seconds / size)
            return f"{n} {unit}{'s' if n > 1 else ''}"
    return f"{round(seconds / 60)} minutes"


def conversation(messages: list[dict[str, Any]], utc_offset: int = 0) -> list[dict[str, str]]:
    """The messages as turns for the model. Several in a row by the same side become one turn."""
    turns: list[dict[str, str]] = []
    before: Optional[float] = None
    for m in messages:
        if m["role"] == "user":
            text = m["text"]
            if before is None:
                text = f"({_clock(m['created'], utc_offset)})\n{text}"
            elif m["created"] - before > PAUSE:
                text = f"({_gap(m['created'] - before)} later: {_clock(m['created'], utc_offset)})\n{text}"
            role = "user"
        else:
            # As it was asked for, so that the examples in the history match the instructions.
            parts = m["parts"] or [Part(text=m["text"]).model_dump()]
            text = json.dumps({"thought": m["thought"], "parts": [{k: p[k] for k in (*HOW, "text")} for p in parts], "remember": []}, ensure_ascii=False)
            role = "assistant"
            if not turns:  # chat templates want the other side to start
                turns.append({"role": "user", "content": "(The chat is open.)"})
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += "\n" + text
        else:
            turns.append({"role": role, "content": text})
        before = m["created"]
    return turns


def _model(character: dict[str, Any]) -> dict[str, str]:
    return {"use_model": character["model"]} if character["model"] else {}


def reply_request(character: dict[str, Any], chat: dict[str, Any], memories: list[dict[str, Any]], summary: str, messages: list[dict[str, Any]],
                  utc_offset: int = 0) -> dict[str, Any]:
    return {
        **_model(character),
        "messages": [{"role": "system", "content": system_prompt(character, chat, memories, summary)}, *conversation(messages, utc_offset)],
        "reasoning_effort": "off", "max_tokens": MAX_TOKENS, "temperature": 0.9, "top_p": 0.95,
        "response_format": {"type": "json_schema", "json_schema": {"name": "message", "strict": True, "schema": SCHEMA}},
    }


def join(texts: list[str]) -> str:
    """The parts of a message as one text. Chinese and Japanese have no spaces between sentences."""
    out = ""
    for text in texts:
        out += ("" if not out or re.search(r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]$", out) else " ") + text
    return out


def _part(data: Any) -> Optional[Part]:
    if not isinstance(data, dict) or not isinstance(data.get("text"), str) or not data["text"].strip():
        return None
    how: dict[str, Any] = {}
    for key in HOW[:4]:
        if data.get(key) in get_args(Part.model_fields[key].annotation):
            how[key] = data[key]
    if isinstance(data.get("direction"), str):
        how["direction"] = " ".join(data["direction"].split())[:400]
    if isinstance(data.get("pause"), (int, float)):
        how["pause"] = round(min(MAX_PAUSE, max(0.0, data["pause"])), 2)
    return Part(text=data["text"].strip()[:8000], **how)


def read_answer(text: str) -> Answer:
    """Makes the best of an answer that isn't what was asked for, which a model without grammar support can give."""
    text = re.sub(r"^\s*<think>.*?</think>", "", text, flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    if not text.startswith("{"):
        if not text:
            raise Unreadable("The chat model gave an empty answer")
        return Answer(parts=[Part(text=text[:8000])])
    try:
        data = json.loads(text)
    except ValueError:
        # Cut off in the middle: the parts before that are fine.
        thought = re.match(r'\{\s*"thought"\s*:\s*("(?:[^"\\]|\\.)*")', text)
        data = {"thought": _load(thought[1]) if thought else "", "parts": [_load(p) for p in re.findall(r"\{[^{}]*\}", text)]}
    found = data.get("parts")
    parts = [p for p in map(_part, found if isinstance(found, list) else [data]) if p]
    if not parts:
        raise Unreadable("The chat model's answer has no reply in it")
    learned = []
    for item in data["remember"] if isinstance(data.get("remember"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
            replaces = item.get("replaces")
            learned.append(Learned(text=item["text"].strip()[:500], replaces=replaces if isinstance(replaces, int) else 0))
    thought = data.get("thought")
    return Answer(thought=thought.strip()[:1000] if isinstance(thought, str) else "", parts=parts[:MAX_PARTS], remember=learned[:MAX_LEARNED])


def _load(text: str) -> Any:
    try:
        return json.loads(text, strict=False)
    except ValueError:
        return None


def tokens(text: str) -> int:
    """About how many tokens the model reads this as, rather too many than too few."""
    plain = len(text.encode("ascii", "ignore"))
    return plain // 3 + len(text) - plain + 1


def room_for_chat(context: int, character: dict[str, Any], chat: dict[str, Any], memories: list[dict[str, Any]], summary: str) -> int:
    """How many tokens of conversation fit next to the instructions and the reply."""
    return max(500, min(FULL_TOKENS, (context - MAX_TOKENS - tokens(system_prompt(character, chat, memories, summary))) * 9 // 10))


def to_summarize(messages: list[dict[str, Any]], full: int = FULL_TOKENS) -> list[dict[str, Any]]:
    """The oldest messages, once all of them together are too long to be read for every reply. At most as many as fit in one
    request: ask again without them."""
    # As they are sent: a reply is several times longer with its thought and its directions than its words are.
    sizes = [tokens(conversation([m])[-1]["content"]) for m in messages]
    if len(messages) < 2 or sum(sizes) <= full:
        return []
    kept, end = 0, 1
    for i in range(len(messages) - 1, 0, -1):
        kept += sizes[i]
        if kept > full * KEEP:
            end = min(i + 1, len(messages) - 1)
            break
    taken = 0
    for i in range(end):
        taken += tokens(messages[i]["text"])
        if i and taken > full:
            return messages[:i]
    return messages[:end]


def summary_request(character: dict[str, Any], summary: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    name = character["name"]
    said = "\n".join(f"{name if m['role'] == 'character' else 'The other person'}: {m['text']}" for m in messages)
    earlier = f"What happened before that:\n{summary}\n\n" if summary else ""
    return {
        **_model(character),
        "messages": [
            {"role": "system", "content": f"You keep the notes of a chat between {name} and another person. Summarize what happened, in at most 400 words of "
             f"plain text: what the two talked about, what they told each other, how things stand between them and what is still open. "
             f"Include what the earlier notes say, if there are any. Write in the third person, and only what is in the chat."},
            {"role": "user", "content": f"{earlier}The chat:\n{said}"},
        ],
        "reasoning_effort": "off", "max_tokens": 1500, "temperature": 0.3,
    }
