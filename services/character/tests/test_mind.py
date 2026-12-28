import json

import pytest
from conftest import answer, part

from poly_character import mind
from poly_character.mind import Unreadable, conversation, read_answer, reply_request, reworded, system_prompt, to_summarize
from poly_character.models import Part, Profile, Scene

MARA = {"id": "mara"} | Profile(name="Mara", personality="Sarcastic.",
               voice={"engine": "qwen-tts", "id": "me", "description": "Husky."}).model_dump()
BAR = Scene(title="Friday", style="Short sentences.").model_dump() | {"actions": {}, "context": ""}


def msg(i, role, text, at=0.0, parts=(), thought="", by="mara", action=""):
    return {"id": i, "role": role, "character_id": by if role == "character" else None, "name": by.title() if role == "character" else None, "action": action, "context": None, "yours": role == "user",
            "text": text, "created": at, "parts": list(parts), "thought": thought, "tools": []}


def test_the_prompt_has_what_is_known_and_nothing_else():
    text = system_prompt(MARA, BAR, [{"id": 7, "text": "Sam has a cat.", "chat_id": None}], "")
    assert "You are Mara" in text and "# Personality\nSarcastic." in text and "# How Mara talks\nShort sentences." in text and "7. Sam has a cat." in text
    assert "# Mara's voice\nHusky." in text
    assert "Backstory" not in text and "situation\n" not in text and "What was said before" not in text
    assert "temperament" not in text and "from this chat" not in text and "Friday" not in text


def test_the_prompt_tells_what_belongs_to_the_character_and_what_to_the_chat():
    character = MARA | {"temperament": {"pride": 20, "sarcasm": 80}}
    memories = [{"id": 7, "text": "Sam has a cat.", "chat_id": None}, {"id": 8, "text": "Sam is a pirate.", "chat_id": "bar"}]
    text = system_prompt(character, BAR | {"situation": "On a ship."}, memories, "")
    assert "- sarcastic: 80\n- proud, triumphant: 20\n" in text and "# The situation\nOn a ship." in text
    always, here = text.index("# What Mara remembers\n7. Sam has a cat."), text.index("# What Mara remembers from this chat")
    assert always < here < text.index("8. Sam is a pirate.")


def test_other_words_keep_how_they_are_said():
    parts = [Part(text="Well, hello there.", emotion="joy"), Part(text="I mised you.", emotion="sadness", pause=1), Part(text="Come in!", delivery="loud")]
    said = lambda text: [(p.emotion, p.delivery, p.text) for p in reworded(parts, text)]  # noqa: E731
    assert said("Well, hello there. I missed you. Come in!") == [("joy", "normal", "Well, hello there."), ("sadness", "normal", "I missed you."), ("neutral", "loud", "Come in!")]
    assert said("Well, hello there. I mised you. A lot. Come in!")[1] == ("sadness", "normal", "I mised you. A lot.")
    assert said("Well, hello there. Come in!") == [("joy", "normal", "Well, hello there."), ("neutral", "loud", "Come in!")]
    assert mind.join([p.text for p in reworded(parts, "Go away")]) == "Go away"
    assert [p.text for p in reworded([Part(text="你好。"), Part(text="再见。")], "你好。明天见。")] == ["你好。", "明天见。"]


def test_a_system_message_of_its_own():
    memories = [{"id": 7, "text": "Sam has {name} and a cat.", "chat_id": None}]
    own = 'You are {name}.\n\n{backstory}\n\n{personality}\n\n\n{memories}\n\n{tools}\nAnswer like {"text": "Hi", "by": "{name}"} or {this}.\n\n{summary}'
    assert system_prompt(MARA | {"system_message": own}, BAR, memories, "") == (
        "You are Mara.\n\n# Personality\nSarcastic.\n\n# What Mara remembers\n7. Sam has {name} and a cat.\n\n"
        'Answer like {"text": "Hi", "by": "Mara"} or {this}.\n\n' + mind.FORMAT.format(name="Mara"))
    assert reply_request(MARA | {"system_message": "Be brief."}, BAR, memories, "", [msg(1, "user", "Hi")])["messages"][0]["content"].startswith("Be brief.\n\nAnswer with JSON:")
    placed = system_prompt(MARA | {"system_message": "{format}\n\nBe brief."}, BAR, memories, "")
    assert placed.startswith("Answer with JSON:") and placed.endswith("Be brief.") and placed.count("Answer with JSON:") == 1
    # The usual one, written out, is the same as none.
    everything = MARA | {"tagline": "A bartender", "backstory": "Born\n\n\nin Cork.", "temperament": {"pride": 20}, "agent": True}
    scene = BAR | {"situation": "On a ship.", "user": "Sam"}
    usual = system_prompt(everything, scene, memories, "They met.")
    assert usual == system_prompt(everything | {"system_message": mind.SYSTEM_MESSAGE}, scene, memories, "They met.")
    headings = [line for line in usual.splitlines() if line.startswith("# ")]
    assert headings == ["# Mara in a few words", "# Personality", "# Backstory", "# Mara's temperament", "# How Mara talks", "# The situation", "# Who the other person is",
                        "# Mara's voice", "# What Mara can do", "# What Mara remembers", "# What was said before the messages below"]
    assert "Born\n\n\nin Cork." in usual


def test_turns():
    turns = conversation([msg(1, "character", "Hello."), msg(2, "user", "You're ugly", 60), msg(3, "user", "Sorry", 70),
                          msg(4, "character", "Charming.", 80, [part("Charming.", "sarcasm", direction="Slow clap.", pause=0.8)], "Rude."),
                          msg(5, "user", "Hi again", 80 + 3 * 86400)], MARA, utc_offset=120)
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant", "user"]
    assert json.loads(turns[1]["content"])["parts"][0]["text"] == "Hello."
    assert turns[2]["content"] == "You're ugly\nSorry"
    said = json.loads(turns[3]["content"])
    assert said == {"thought": "Rude.", "parts": [part("Charming.", "sarcasm", direction="Slow clap.", pause=0.8)], "remember": []}
    # The examples in the history look like what is asked for.
    assert list(said) == mind.SCHEMA["required"] and list(said["parts"][0]) == list(mind.SCHEMA["properties"]["parts"]["items"]["properties"])
    assert turns[4]["content"] == "(3 days later: Sunday, 04 January 1970, 02:01)\nHi again"


def test_the_first_message_says_what_time_it_is():
    assert conversation([msg(1, "user", "Hi")], MARA, 60) == [{"role": "user", "content": "(Thursday, 01 January 1970, 01:00)\nHi"}]


def test_a_request_is_held_to_the_schema():
    request = reply_request(MARA, BAR, [], "", [msg(1, "user", "Hi")])
    schema = request["response_format"]["json_schema"]["schema"]
    assert schema is mind.SCHEMA and "sarcasm" in schema["properties"]["parts"]["items"]["properties"]["emotion"]["enum"]
    rules = request["messages"][0]["content"]
    for name in (*mind.HOW, "thought", "remember", *(word for words in mind.VALUES.values() for word in words)):
        assert name in rules, name


def test_reading_answers():
    a = read_answer("<think>hm</think>\n" + answer(parts=[part("Wow.", "sarcasm", direction=" Slow\n clap "), part(" Thanks. ", pause=0.6)],
                                                   remember=[("Sam is rude.", 3)]))
    assert a.text == "Wow. Thanks." and a.thought == "Hm."
    assert [(p.emotion, p.direction, p.pause) for p in a.parts] == [("sarcasm", "Slow clap", 0), ("neutral", "", 0.6)]
    assert (a.remember[0].text, a.remember[0].replaces) == ("Sam is rude.", 3)
    assert read_answer("```json\n" + answer("Fenced") + "\n```").text == "Fenced"
    # Without grammar support a model may answer with anything.
    assert read_answer("Just text.").text == "Just text." and read_answer("Just text.").parts[0].plain
    odd = read_answer('{"parts": [{"emotion": "furious", "pace": 3, "pause": 60, "text": "Hm"}, "x", {"text": ""}], "remember": "nothing"}')
    assert len(odd.parts) == 1 and odd.parts[0].plain and odd.parts[0].pause == mind.MAX_PAUSE and odd.remember == []
    assert read_answer('{"emotion": "joy", "text": "No parts"}').parts[0].emotion == "joy"
    cut = read_answer('{"thought": "x", "parts": [{"emotion": "anger", "text": "Get \\"out\\""}, {"emotion": "joy", "text": "Wai')
    assert cut.text == 'Get "out"' and cut.parts[0].emotion == "anger" and cut.thought == "x"
    for bad in ("", '{"emotion": "joy"}', '{"thought": "never got to the rep'):
        with pytest.raises(Unreadable):
            read_answer(bad)


def test_an_answer_that_was_not_held_to_the_schema():
    good = mind.finished(answer(parts=[part("Wow.", " Joy ", pace="Very slow")]))
    assert good.parts[0].emotion == "joy" and good.parts[0].pace == "very_slow"
    assert mind.finished(answer(parts=[part("Wow.", "joy"), part("Hm.", "happy")])) is None  # asked again, or the mood would be lost
    assert mind.finished(answer(parts=[part("Wow.", "joy", delivery=None)])) is None and mind.finished("Wow.") is None


def test_joining_parts():
    assert mind.join(["Well…", "no."]) == "Well… no." and mind.join(["そうですか。", "はい。"]) == "そうですか。はい。"


def test_summarizing_keeps_the_newest_messages():
    messages = [msg(i, "user", "x" * 2950) for i in range(1, 60)]  # about 1000 tokens each, with the time
    old = to_summarize(messages, MARA, 20_000)
    assert old == messages[:20]  # as many as fit in one request
    rest = messages[len(old):]
    while more := to_summarize(rest, MARA, 20_000):
        assert more == rest[:len(more)]
        rest = rest[len(more):]
    assert rest == messages[40:]  # these fit
    assert to_summarize(messages[:21], MARA, 20_000) == messages[:13]  # down to a good third
    for huge in ([msg(1, "user", "a"), msg(2, "user", "y" * 80_000)], [msg(1, "user", "y" * 80_000), msg(2, "user", "a")]):
        assert to_summarize(huge, MARA) == huge[:1] and to_summarize(huge[1:], MARA) == []


def test_what_counts_is_what_is_sent():
    """Short replies are mostly directions."""
    said = [part("Oh.", "sarcasm", direction="Dry and slow, with a breath before the word and a hint of a smile.")] * 6
    messages = [msg(i, "character", "Oh. " * 6, parts=said, thought="Not this again.") for i in range(1, 80)]
    assert sum(len(m["text"]) for m in messages) < 2000 and to_summarize(messages, MARA)
    assert mind.tokens("你好" * 50) > 100


def test_a_small_context_leaves_room_for_the_reply():
    full = mind.room_for_chat(8192, MARA, BAR, [], "")
    assert 1000 < full < 8192 - mind.MAX_TOKENS - mind.tokens(system_prompt(MARA, BAR, [], ""))
    assert mind.room_for_chat(65536, MARA, BAR, [], "") == mind.FULL_TOKENS
