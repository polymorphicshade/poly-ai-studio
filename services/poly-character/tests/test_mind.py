import json

import pytest
from conftest import answer, part

from poly_character import mind
from poly_character.mind import Unreadable, conversation, read_answer, reply_request, system_prompt, to_summarize
from poly_character.models import Profile

MARA = Profile(name="Mara", personality="Sarcastic.", style="Short sentences.",
               voice={"engine": "qwen-tts", "id": "me", "description": "Husky."}).model_dump()


def msg(i, role, text, at=0.0, parts=(), thought=""):
    return {"id": i, "role": role, "text": text, "created": at, "parts": list(parts), "thought": thought}


def test_the_prompt_has_what_is_known_and_nothing_else():
    text = system_prompt(MARA, [{"id": 7, "text": "Sam has a cat."}], "")
    assert "You are Mara" in text and "# Personality\nSarcastic." in text and "# How Mara talks\nShort sentences." in text and "7. Sam has a cat." in text
    assert "# Mara's voice\nHusky." in text
    assert "Backstory" not in text and "situation\n" not in text and "What was said before" not in text


def test_turns():
    turns = conversation([msg(1, "character", "Hello."), msg(2, "user", "You're ugly", 60), msg(3, "user", "Sorry", 70),
                          msg(4, "character", "Charming.", 80, [part("Charming.", "sarcasm", direction="Slow clap.", pause=0.8)], "Rude."),
                          msg(5, "user", "Hi again", 80 + 3 * 86400)], utc_offset=120)
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant", "user"]
    assert json.loads(turns[1]["content"])["parts"][0]["text"] == "Hello."
    assert turns[2]["content"] == "You're ugly\nSorry"
    said = json.loads(turns[3]["content"])
    assert said == {"thought": "Rude.", "parts": [part("Charming.", "sarcasm", direction="Slow clap.", pause=0.8)], "remember": []}
    # The examples in the history look like what is asked for.
    assert list(said) == mind.SCHEMA["required"] and list(said["parts"][0]) == list(mind.SCHEMA["properties"]["parts"]["items"]["properties"])
    assert turns[4]["content"] == "(3 days later: Sunday, 04 January 1970, 02:01)\nHi again"


def test_the_first_message_says_what_time_it_is():
    assert conversation([msg(1, "user", "Hi")], 60) == [{"role": "user", "content": "(Thursday, 01 January 1970, 01:00)\nHi"}]


def test_a_request_is_held_to_the_schema():
    request = reply_request(MARA, [], "", [msg(1, "user", "Hi")])
    schema = request["response_format"]["json_schema"]["schema"]
    assert schema is mind.SCHEMA and "sarcasm" in schema["properties"]["parts"]["items"]["properties"]["emotion"]["enum"]
    rules = request["messages"][0]["content"]
    for name in (*mind.HOW, "thought", "remember"):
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


def test_joining_parts():
    assert mind.join(["Well…", "no."]) == "Well… no." and mind.join(["そうですか。", "はい。"]) == "そうですか。はい。"


def test_summarizing_keeps_the_newest_messages():
    messages = [msg(i, "user", "x" * 1000) for i in range(1, 60)]
    old = to_summarize(messages)
    assert old == messages[:len(old)] and len(messages) - len(old) == mind.KEEP_CHARS // 1000
    assert to_summarize(messages[:30]) == []
    huge = [msg(1, "user", "a"), msg(2, "user", "y" * 50_000)]
    assert to_summarize(huge) == huge[:1]
