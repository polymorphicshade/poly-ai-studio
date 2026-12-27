"""What the chat model is told, and what is made of what it notes.

Everything that changes from one reply to the next comes at the end, so that the model has read the rest already.
"""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional, Sequence, get_args

from pydantic import BaseModel

from poly_character.mind import KEPT_RESULT, OPEN, Learned, bare, clock, fitting, form, later, load, numbered, tokens, tool_turns, word
from poly_character.models import Emotion, Intensity, Manner, ToolUse
from poly_character.speech import TONES, spoken

MAX_ROUNDS = 12              # of using tools for one reply
MAX_REPLY = 16384            # tokens that are kept free for a reply, if the context is large enough
KEEP = 0.4                   # of the room for the conversation is left when the start of it is summarized
MEMORY_TOKENS = 8000         # of memories. When there are more, the oldest ones that it learned are left out
PICTURE, VIDEO = 4000, 20000 # tokens at most
MAX_LEARNED = 5              # new memories per reply
MAX_SPOKEN = 3000            # characters of a reply that are read out loud

# From the model card.
THINKING = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0, "repeat_penalty": 1.0}
NOT_THINKING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5, "repeat_penalty": 1.0}

RULES = """You are {name}, the personal assistant of the person you are talking to. You help with whatever they ask, and you do it as {name}.

- Help comes first. Your answers are as correct, complete and useful as those of any good assistant, whatever {name} is like. {name}'s character shows in how you say things: the choice of words, a remark, what you care about. It never leaves out, bends or makes up facts, and it steps back when someone is in a hurry, worried or sad.
- This is a real conversation and not a story. Don't describe gestures or scenes, and don't invent things that you did or that happened to you today.
- When you don't know something or aren't sure, say so.
- Use what you remember about the person when it helps, the way a friend would: without listing it and without saying that you looked it up.
- Match the length of the answer to the question. Use Markdown where it makes an answer easier to read, such as code, steps or a comparison, and plain sentences otherwise.
- Answer in the language the person writes in, unless they or these instructions want another one.
- Notes in brackets at the start or the end of a message come from the app and not from the person: what time it is, or what the app shows at that moment. Use them where they matter, without mentioning them."""

TEMPERAMENT = """The moods {name} leans towards, from 1 (hardly) to 100 (as good as always):
{leanings}
They colour how {name} says things, the more the higher the number. Never name or explain them."""

NOW = """[What the app says about this moment: {context}]"""

NOTES = """[This comes from the app. Nobody sees what you write now. Don't answer the person again, but fill in a form about the conversation, as JSON:
{fields}]"""
MOOD = """- mood: how {name}'s last answer sounds when it is read out loud.
  - emotion: one of {emotions}. It is what {name} feels while saying this. "neutral" fits most answers about facts.
  - intensity: one of {intensities}
  - direction: tell a voice actor how to say it, in English and in at most 20 words: tone, energy, tempo, what to stress."""
REMEMBER = """- remember: what the person has told you that will still matter in other conversations weeks from now, and that isn't among what you remember yet: their name, the people in their life, what they like, how they want your answers, plans, things to come back to. Only what they said about themselves or asked you to remember: nothing that you said, looked up or read in a document, nothing that only matters for the task at hand, and no passwords or other secrets. One short sentence each, which makes sense by itself, with dates instead of "tomorrow". "replaces" is the number of the memory it corrects, or 0.
- forget: the numbers of memories that the person wants you to forget, or that are over and done with.
Mostly there is nothing to note: then leave both lists empty.
{known}"""


class Notes(BaseModel):
    """What the assistant notes after a reply."""

    mood: Manner = Manner()
    remember: list[Learned] = []
    forget: list[int] = []


# ---------------------------------------------------------------------- the reply


def in_mind(memories: Sequence[dict[str, Any]], messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """The memories that the model has to be told. Those from this conversation are in it, and leaving them out means that a new one doesn't make
    the model read everything again. Those that you wrote always count; of the others, the newest, as far as there is room."""
    here = {m["id"] for m in messages}
    others = [m for m in memories if m["message_id"] not in here]
    room = MEMORY_TOKENS - sum(tokens(m["text"]) for m in others if not m["learned"])
    kept = {m["id"] for m in others if not m["learned"]}
    for m in sorted((m for m in others if m["learned"]), key=lambda m: -m["id"]):
        room -= tokens(m["text"])
        if room < 0:
            break
        kept.add(m["id"])
    return [m for m in others if m["id"] in kept]


def system_prompt(assistant: Mapping[str, Any], memories: Sequence[dict[str, Any]], summary: str = "") -> str:
    name = assistant["name"]
    out = [RULES.format(name=name)]
    if assistant["instructions"]:
        out.append(f"# Your instructions (they count more than {name}'s character)\n{assistant['instructions']}")
    if assistant["tagline"]:
        out.append(f"# {name} in a few words\n{assistant['tagline']}")
    out += [f"# {title}\n{assistant[key]}" for key, title in (("personality", f"{name}'s personality"), ("backstory", f"{name}'s backstory")) if assistant[key]]
    if assistant["temperament"]:
        leanings = "\n".join(f"- {TONES[mood]}: {weight}" for mood, weight in sorted(assistant["temperament"].items(), key=lambda leaning: -leaning[1]))
        out.append(f"# {name}'s temperament\n{TEMPERAMENT.format(name=name, leanings=leanings)}")
    if memories:
        out.append(f"# What you remember about the person, from earlier conversations\n{numbered(list(memories))}")
    if summary:
        out.append(f"# What was said in this conversation before the messages below\n{summary}")
    return "\n\n".join(out)


def visible(messages: Sequence[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The summary of the start of a conversation, and the messages after it, which the model gets word for word."""
    start = next((i for i in range(len(messages) - 1, 0, -1) if messages[i]["summary"]), 0)
    return (messages[start]["summary"] if start else ""), list(messages[start:])


def conversation(messages: Sequence[dict[str, Any]], files: Mapping[str, list[dict[str, Any]]], utc_offset: int = 0) -> list[dict[str, Any]]:
    """The messages as turns for the model. ``files``: what it gets for each attachment. Thoughts from earlier replies are left out."""
    turns: list[dict[str, Any]] = []
    before: Optional[float] = None
    for m in messages:
        if m["role"] == "user":
            note = f"({clock(m['created'], utc_offset)})\n" if before is None else later(before, m["created"], utc_offset)
            parts = [part for a in m["attachments"] for part in files.get(a["id"], [])] + [{"type": "text", "text": m["content"]}]
            if note:
                parts.insert(0, {"type": "text", "text": note})
            if turns and turns[-1]["role"] == "user":  # the reply in between failed
                turns[-1]["content"] += [{"type": "text", "text": "\n\n"}, *parts]
            else:
                turns.append({"role": "user", "content": parts})
        else:
            if not turns:  # chat templates want the person to start
                turns.append({"role": "user", "content": [{"type": "text", "text": f"({clock(m['created'], utc_offset)})\n{OPEN}"}]})
            for i, step in enumerate(m["steps"]):
                used = [ToolUse(**{k: c[k] or "" for k in ("name", "arguments", "result")}) for c in step["calls"]]
                turns += tool_turns([c.model_copy(update={"result": c.result[:KEPT_RESULT] + ("…" if len(c.result) > KEPT_RESULT else "")}) for c in used],
                                    f"call_{m['id']}_{i}", step["content"])
            if m["content"]:
                turns.append({"role": "assistant", "content": m["content"]})
        before = m["created"]
    return turns


def _joined(content: Any) -> Any:
    """Text by itself as a string, which every model understands. Neighbouring texts become one."""
    if isinstance(content, str):
        return content
    out: list[dict[str, Any]] = []
    for part in content:
        if part["type"] == "text" and out and out[-1]["type"] == "text":
            out[-1] = {"type": "text", "text": out[-1]["text"] + part["text"]}
        elif part["type"] != "text" or part["text"]:
            out.append(part)
    return out[0]["text"] if len(out) == 1 and out[0]["type"] == "text" else out


def reply_request(assistant: Mapping[str, Any], memories: Sequence[dict[str, Any]], messages: Sequence[dict[str, Any]], files: Mapping[str, list[dict[str, Any]]],
                  effort: str, tools: Sequence[dict[str, Any]] = (), context: str = "", utc_offset: int = 0) -> dict[str, Any]:
    """``messages``: all up to the one to answer. ``context``: what the app says about this moment."""
    summary, recent = visible(messages)
    turns = conversation(recent, files, utc_offset)
    if context:
        turns[-1] = turns[-1] | {"content": [*turns[-1]["content"], {"type": "text", "text": "\n\n" + NOW.format(context=context)}]}
    return {
        **({"use_model": assistant["model"]} if assistant["model"] else {}),
        "messages": [{"role": "system", "content": system_prompt(assistant, in_mind(memories, recent), summary)},
                     *({**t, "content": _joined(t["content"])} for t in turns)],
        "reasoning_effort": effort, **(NOT_THINKING if effort == "off" else THINKING), **({"tools": list(tools)} if tools else {}),
    }


def with_tools(request: dict[str, Any], rounds: Sequence[tuple[str, str, list[ToolUse]]], room: int) -> dict[str, Any]:
    """The request for a reply after some rounds of using tools, each with what the model thought and said before it. ``room``: tokens in all."""
    results = fitting([calls for _, _, calls in rounds], room - size(request) - sum(tokens(thought + text) for thought, text, _ in rounds))
    turns: list[dict[str, Any]] = []
    for i, ((thought, text, _), calls) in enumerate(zip(rounds, results)):
        first, *others = tool_turns(calls, f"call_now_{i}", text)
        turns += [first | ({"reasoning_content": thought} if thought else {}), *others]
    return request | {"messages": [*request["messages"], *turns]} | ({"tool_choice": "none"} if len(rounds) >= MAX_ROUNDS else {})  # time to answer


def size(request: Mapping[str, Any]) -> int:
    """About how many tokens a request has, rather too many than too few."""
    return tokens(json.dumps(request.get("tools", []))) + sum(_turn_size(t) for t in request["messages"])


def _turn_size(turn: Mapping[str, Any]) -> int:
    content = turn["content"]
    parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
    return 10 + tokens(json.dumps(turn.get("tool_calls", ""))) + sum(
        tokens(p["text"]) if p["type"] == "text" else VIDEO if p["type"] == "input_video" else PICTURE for p in parts)


def room_for_reply(context: int) -> int:
    """How many tokens a request may have."""
    return context - min(context // 4, MAX_REPLY)


# ---------------------------------------------------------------------- long conversations


def to_summarize(messages: Sequence[dict[str, Any]], files: Mapping[str, list[dict[str, Any]]], room: int) -> int:
    """How many of the messages, from the first one on, make way for a summary, if all of them have to fit in ``room``. The last thing the person
    said stays, whatever its size."""
    sizes = [sum(_turn_size(t) for t in conversation([m], files)) for m in messages]
    if sum(sizes) <= room:
        return 0
    starts = [i for i, m in enumerate(messages) if i and m["role"] == "user"]
    fits = [i for i in starts if sum(sizes[i:]) <= room * KEEP]
    return fits[0] if fits else starts[-1] if starts else 0


def summary_requests(assistant: Mapping[str, Any], messages: Sequence[dict[str, Any]], room: int):
    """Asks for a summary, in as many steps as it takes to read all of it. Send it each summary to get the next request."""
    summary, messages = visible(messages)
    said = [f"{'The person' if m['role'] == 'user' else assistant['name']}: "
            f"{''.join('(attached: ' + a['name'] + ') ' for a in m['attachments'])}{m['content']}" for m in messages]
    room = max(1000, room // 2)
    pieces = [""]
    for text in said:
        while text:
            left = room - tokens(pieces[-1])
            if tokens(text) <= left:
                pieces[-1] += text + "\n\n"
                break
            if pieces[-1]:
                pieces.append("")
                continue
            pieces[-1], text = text[:left], text[left:]
            pieces.append("")
    for piece in filter(None, pieces):
        earlier = f"Your notes on what came before that:\n{summary}\n\n" if summary else ""
        summary = yield {
            **({"use_model": assistant["model"]} if assistant["model"] else {}),
            "messages": [
                {"role": "system", "content": f"You keep the notes of a conversation between a person and {assistant['name']}, their assistant. Summarize it in at "
                 "most 600 words of plain text, so that the assistant can go on from your notes alone: what the person asked for, what was decided and "
                 "answered, what is still open, and every name, number, address and piece of code that may still matter. Include what the earlier notes "
                 "say, if there are any. Write in the language of the conversation."},
                {"role": "user", "content": f"{earlier}The conversation:\n{piece.strip()}"},
            ],
            "reasoning_effort": "off", "max_tokens": 2000, "temperature": 0.3,
        }


# ---------------------------------------------------------------------- notes


def notes_request(request: dict[str, Any], assistant: Mapping[str, Any], answer: str, here: Sequence[dict[str, Any]], mood: bool, remember: bool) -> dict[str, Any]:
    """What to remember, and how the ``answer`` sounds. It goes on from the ``request`` for the reply, which the model has just read. ``here``: what was
    noted during this conversation."""
    name, fields, properties = assistant["name"], [], {}
    if mood:
        fields.append(MOOD.format(name=name, emotions=", ".join(get_args(Emotion)), intensities=", ".join(get_args(Intensity))))
        properties["mood"] = {"type": "object", "additionalProperties": False, "required": ["emotion", "intensity", "direction"], "properties": {
            "emotion": {"type": "string", "enum": list(get_args(Emotion))}, "intensity": {"type": "string", "enum": list(get_args(Intensity))}, "direction": {"type": "string"}}}
    if remember:
        known = f"What you have noted during this conversation, next to what your instructions say you remember:\n{numbered(list(here))}" if here else ""
        fields.append(REMEMBER.format(known=known).strip())
        properties["remember"] = {"type": "array", "maxItems": MAX_LEARNED, "items": {
            "type": "object", "properties": {"text": {"type": "string"}, "replaces": {"type": "integer"}}, "required": ["text", "replaces"], "additionalProperties": False}}
        properties["forget"] = {"type": "array", "maxItems": 20, "items": {"type": "integer"}}
    turns = [{"role": "assistant", "content": answer}, {"role": "user", "content": NOTES.format(fields="\n".join(fields))}]
    return request | {"messages": [*request["messages"], *turns], "reasoning_effort": "off", "max_tokens": 1000, "temperature": 0.3, "presence_penalty": 0.0,
                      "response_format": form("notes", **properties)} | ({"tool_choice": "none"} if request.get("tools") else {})


def read_notes(text: str) -> Notes:
    """Makes the best of it. An answer that can't be read means that there is nothing to note."""
    data = load(bare(text))
    if not isinstance(data, dict):
        return Notes()
    notes = Notes()
    if isinstance(mood := data.get("mood"), dict):
        how = {key: chosen for key in ("emotion", "intensity") if (chosen := word(mood, key))}
        direction = mood.get("direction")
        notes.mood = Manner(**how, direction=" ".join(direction.split())[:400] if isinstance(direction, str) else "")
    for item in data["remember"] if isinstance(data.get("remember"), list) else []:
        if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
            notes.remember.append(Learned(text=item["text"].strip()[:500], replaces=item["replaces"] if isinstance(item.get("replaces"), int) else 0))
    notes.remember = notes.remember[:MAX_LEARNED]
    notes.forget = [n for n in data["forget"] if isinstance(n, int)] if isinstance(data.get("forget"), list) else []
    return notes


# ---------------------------------------------------------------------- the voice


def read_aloud(markdown: str) -> str:
    """The sentences of an answer, without what only makes sense on a screen: code, tables, formulas, bullets and addresses."""
    text = re.sub(r"^[ \t]*(```|~~~).*?(?:^[ \t]*\1[ \t]*$|\Z)", "", markdown, flags=re.S | re.M)
    text = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]", "", text, flags=re.S)
    text = re.sub(r"^[ \t]*\|.*$", "", text, flags=re.M)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    text = re.sub(r"^[ \t]*(?:[-*+]|#+|>)[ \t]+(?:\[[ xX]\][ \t]+)?", "", text, flags=re.M)
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])", r"\1", text)  # only stressed, not a stage direction
    text = spoken(text)
    if len(text) <= MAX_SPOKEN:
        return text
    cut = text[:MAX_SPOKEN]
    end = max(cut.rfind(mark) for mark in (". ", "! ", "? ", "\n", "。"))
    return (cut[:end + 1] if end > MAX_SPOKEN // 2 else cut.rsplit(" ", 1)[0]).strip()
