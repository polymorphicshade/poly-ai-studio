import time

from poly_assistant.mind import MAX_SPOKEN, MEMORY_TOKENS, conversation, in_mind, read_aloud, read_notes, summary_requests, to_summarize
from poly_character.mind import tokens


def message(i, role, content, created=None, **more):
    return {"id": i, "role": role, "content": content, "created": created or 1_700_000_000 + i, "attachments": [], "steps": [], "summary": "", "reasoning": ""} | more


def test_what_is_read_out_loud():
    text = "# Bread\n\nMix *gently*, **then** wait.\n\n| a | b |\n|---|---|\n\n- [x] Flour\n- Salt 🧂\n\n```\ncode\n```\n$$x^2$$\n> See [this](https://a.b).\n~~~\nnever closed"
    assert read_aloud(text) == "Bread\nMix gently, then wait.\nFlour\nSalt\nSee this."
    assert read_aloud("*Note* that 2 * 3 * 4 is 24.").startswith("Note that")
    long = read_aloud("A sentence that goes on. " * 300)
    assert len(long) <= MAX_SPOKEN and long.endswith("goes on.")
    assert read_aloud("```\nx\n```") == read_aloud("🙂") == ""


def test_the_time():
    """Only where it says something new."""
    start = 1_700_000_000
    turns = conversation([message(1, "user", "Hi", start), message(2, "assistant", "Hello", start + 5), message(3, "user", "Still there?", start + 60),
                          message(4, "assistant", "", start + 65, status="error"), message(5, "user", "Morning", start + 9 * 3600)], {}, 60)
    texts = ["".join(p["text"] for p in t["content"]) if isinstance(t["content"], list) else t["content"] for t in turns]
    assert texts == ["(Tuesday, 14 November 2023, 23:13)\nHi", "Hello", "Still there?\n\n(9 hours later: Wednesday, 15 November 2023, 08:13)\nMorning"]


def test_too_many_memories():
    mine = {"id": 0, "text": "Mine", "learned": False, "message_id": None}
    learned = [{"id": i, "text": f"{i} " + "word " * 100, "learned": True, "message_id": i} for i in range(1, 200)]
    kept = in_mind([mine, *learned], [message(199, "assistant", "x")])
    assert kept[0] == mine and [m["id"] for m in kept[1:]] == list(range(199 - len(kept) + 1, 199)) and len(kept) < 100
    assert sum(tokens(m["text"]) for m in kept) <= MEMORY_TOKENS


def test_notes_that_make_no_sense():
    for text in ("", "Sure!", "[]", '{"mood": 1, "remember": "x", "forget": {}}', '{"remember": [{"text": " "}, 3], "forget": ["a"]}'):
        notes = read_notes(text)
        assert notes.remember == [] == notes.forget and notes.mood.plain
    notes = read_notes('```json\n{"mood": {"emotion": "JOY", "intensity": "huge", "direction": " a \\n b "}, "remember": [{"text": "A", "replaces": "x"}]}\n```')
    assert (notes.mood.emotion, notes.mood.intensity, notes.mood.direction, notes.remember[0].replaces) == ("joy", "moderate", "a b", 0)


def test_making_room():
    chat = [message(i, "assistant" if i % 2 else "user", "word " * 300) for i in range(10)]
    assert to_summarize(chat, {}, 100_000) == 0
    count = to_summarize(chat, {}, 3000)
    assert count and chat[count]["role"] == "user" and count < 9
    assert to_summarize(chat[:1], {}, 10) == 0  # there is nothing before it
    # Read in pieces, each with the summary of those before
    requests = summary_requests({"name": "Ada", "model": ""}, [message(0, "user", "start " * 2000), message(1, "assistant", "the end")], 3000)
    request, seen = next(requests), []
    try:
        while True:
            seen.append(request["messages"][1]["content"])
            request = requests.send(f"S{len(seen)}")
    except StopIteration:
        pass
    assert len(seen) > 2 and "S1" in seen[1] and seen[-1].endswith("Ada: the end") and all(tokens(s) < 1700 for s in seen)
    assert sum(s.count("start") for s in seen) >= 1990 and time.time()
