"""What people do apart from what they say, and several characters in one chat."""

import base64
import io
import json
import re
import sqlite3

import pytest
from conftest import WAV, Client, answer
from PIL import Image

from poly_character import mind, rooms
from poly_character.app import create_app
from poly_character.models import Profile, Scene

VOICE = {"engine": "qwen-tts", "id": "ryan", "language": "English", "description": "Dry"}


def prompt(gateway, i=-1):
    return gateway.chats[i]["messages"][0]["content"]


def heard(gateway, i=-1):
    """What the chat model reads last."""
    return gateway.chats[i]["messages"][-1]["content"]


def said(chat):
    return [(m["name"], m["text"]) for m in chat["messages"]]


def person(client, name, **profile):
    return client.post("/api/characters", json={"name": name, **profile}).json()["id"]


@pytest.fixture()
def group(client):
    """The ids of a chat and of the two in it."""
    mara, teo = person(client, "Mara", tagline="Bartender", personality="Secretly kind."), person(client, "Teo", tagline="Astronomer", personality="Shy.")
    chat = client.post(f"/api/characters/{mara}/chats", json={"title": "Bar", "characters": [mara, teo]}).json()
    assert chat["characters"] == [mara, teo] and chat["character_id"] == mara and chat["actions"] == {}
    return chat["id"], mara, teo


# ---------------------------------------------------------------------- actions


def test_an_action_counts_until_it_changes(client, gateway):
    chat = client.make()
    client.say(chat, "Hi")
    assert "at this moment" not in heard(gateway)
    now = client.say(chat, "Look", action=" standing on the table ")
    assert now["actions"] == {"user": "standing on the table"} and now["messages"][0]["action"] == "standing on the table" and now["messages"][0]["text"] == "Look"
    assert "(The other person, from now on: standing on the table)\nLook" in heard(gateway) and "- The other person: standing on the table" in heard(gateway)
    client.say(chat, "Well?")  # not said again, but it still counts
    assert "from now on" not in heard(gateway) and "- The other person: standing on the table" in heard(gateway)
    assert "from now on: standing on the table)\nLook" in json.dumps(gateway.chats[-1]["messages"], ensure_ascii=False).replace("\\n", "\n")
    now = client.say(chat, "Fine", action="")
    assert now["actions"] == {} and "(The other person, no longer: standing on the table)\nFine" in heard(gateway) and "at this moment" not in heard(gateway)
    assert "standing" not in prompt(gateway)
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "Hi", "action": "x" * 501}).status_code == 422


def test_actions_without_words(client, gateway):
    chat = client.make(system_message="You are {name}.")  # which has no place for any of this
    mara = client.owner(chat)
    assert client.put(f"/api/chats/{chat}/action", json={"action": "handing over flowers"}).json()["actions"] == {"user": "handing over flowers"}
    client.put(f"/api/chats/{chat}/action", json={"character_id": mara, "action": "wiping the bar"})
    now = client.post(f"/api/chats/{chat}/turn", json={"wait": True}).json()
    assert [(m["role"], m["action"]) for m in now["messages"]] == [("character", "wiping the bar")] and now["error"] is None
    assert [m["role"] for m in gateway.chats[-1]["messages"]] == ["system", "user"] and mind.OPEN in heard(gateway)
    assert "- The other person: handing over flowers\n- Mara: wiping the bar" in heard(gateway)
    client.post(f"/api/chats/{chat}/turn", json={"wait": True})  # she goes on
    assert [m["role"] for m in gateway.chats[-1]["messages"]] == ["system", "user", "assistant", "user"] and mind.GOES_ON in heard(gateway)
    client.post(f"/api/chats/{chat}/turn", json={"wait": True})  # two of hers in a row aren't one answer
    assert [m["role"] for m in gateway.chats[-1]["messages"]] == ["system", "user", "assistant", "user", "assistant", "user"]
    assert client.put(f"/api/chats/{chat}/action", json={"character_id": "nobody", "action": "x"}).status_code == 404
    client.delete(f"/api/chats/{chat}/messages")
    assert set(client.get(f"/api/chats/{chat}").json()["actions"]) == {"user", mara}  # it is part of the setting


def test_a_greeting_does_not_replace_a_conversation_without_you(client):
    chat = client.make()
    client.post(f"/api/chats/{chat}/turn", json={"wait": True})
    client.put(f"/api/chats/{chat}", json={"greeting": "Hello"})
    client.put(f"/api/characters/{client.owner(chat)}", json={"name": "Mara", "temperament": {"joy": 50}})
    assert [m["text"] for m in client.get(f"/api/chats/{chat}/messages").json()["messages"]] == ["Reply 1"]


# ---------------------------------------------------------------------- several characters


def test_characters_answer_each_other(client, gateway, group):
    chat, mara, teo = group
    gateway.answers = [answer("Evening."), answer("Is that Mars?"), answer("That's a lamp.")]
    client.say(chat, "Hello you two")
    assert "You are Mara" in prompt(gateway) and "  - Teo: Astronomer" in prompt(gateway) and "Shy" not in prompt(gateway) and "Mara: Bartender" not in prompt(gateway)
    assert "The other person: Hello you two" in heard(gateway)
    client.put(f"/api/chats/{chat}/action", json={"character_id": teo, "action": "looking out of the window"})
    client.post(f"/api/chats/{chat}/turn", json={"character_id": teo, "wait": True})
    assert "You are Teo" in prompt(gateway) and "  - Mara: Bartender" in prompt(gateway) and "Secretly kind" not in prompt(gateway)
    [turn] = gateway.chats[-1]["messages"][1:]  # both are others to Teo, who can't read thoughts
    assert "The other person: Hello you two\nMara: Evening." in turn["content"] and "Hm." not in turn["content"] and "- Teo: looking out of the window" in turn["content"]
    now = client.post(f"/api/chats/{chat}/turn", json={"wait": True}).json()  # the next in line
    assert said(now) == [(None, "Hello you two"), ("Mara", "Evening."), ("Teo", "Is that Mars?"), ("Mara", "That's a lamp.")]
    assert [m["role"] for m in gateway.chats[-1]["messages"][1:]] == ["user", "assistant", "user"] and "(Teo, from now on: looking out of the window)\nTeo: Is that Mars?" in heard(gateway)
    assert now["speaker"] == mara and now["replacing"] is None

    # Another one of the last only, by the same one or by another.
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert [n for n, _ in said(now)] == [None, "Mara", "Teo", "Mara"] and said(now)[-1][1] == "Reply 4" and "lamp" not in json.dumps(gateway.chats[-1])
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True, "character_id": teo}).json()
    assert [n for n, _ in said(now)] == [None, "Mara", "Teo", "Teo"]
    for path in ("messages", "reply", "turn"):
        assert client.post(f"/api/chats/{chat}/{path}", json={"text": "Hi", "character_id": "nobody"}).status_code == 404
    assert client.get(f"/api/chats/{chat}/messages").json()["total"] == 4


def test_choosing_who_answers(client, gateway, group):
    chat, mara, teo = group
    assert client.say(chat, "Teo?", character_id=teo)["messages"][-1]["character_id"] == teo
    assert client.say(chat, "Go on")["messages"][-1]["character_id"] == teo  # the model can't tell, so it is the one who spoke last
    now = client.say(chat, "Never mind", reply=False)
    assert len(now["messages"]) == 1 and now["state"] == "idle" and len(gateway.chats) == 2
    now = client.post(f"/api/chats/{chat}/turn", json={"character_id": mara, "wait": True}).json()
    assert now["messages"][-1]["character_id"] == mara and "Never mind" in heard(gateway)


def test_a_message_that_nobody_should_answer(client, gateway, group):
    chat, mara, teo = group
    client.put("/api/me", json={"voice": VOICE, "speak": True})
    assert client.say(chat, "Hello?", reply=False)["messages"][0]["audio"] is True and gateway.chats == []
    # Whoever is about to say something has heard it all the same.
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{chat}/turn", json={"character_id": teo})
    client.post(f"/api/chats/{chat}/messages", json={"text": "Wait", "reply": False})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [(m["text"], m["character_id"]) for m in now["messages"]] == [("Hello?", None), ("Wait", None), ("Reply 1", teo)] and "Wait" in heard(gateway)


def test_the_next_one_while_someone_speaks(client, gateway):
    mara, teo = person(client, "Mara", voice=VOICE), person(client, "Teo", voice={"engine": "chatterbox", "id": "default"})
    chat = client.post(f"/api/characters/{mara}/chats", json={"characters": [teo]}).json()
    assert chat["characters"] == [mara, teo]
    chat = chat["id"]
    gateway.hold = {"qwen-tts"}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Hi"})
    client.until(chat, "speaking")
    client.post(f"/api/chats/{chat}/turn", json={"character_id": teo})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [(m["name"], m["audio"]) for m in now["messages"]] == [(None, False), ("Mara", True), ("Teo", True)]
    assert [path.split("/")[2] for path, _ in gateway.speech] == ["qwen-tts", "chatterbox"]
    assert gateway.gpu == [("qwen-chat", "qwen-tts"), ("qwen-chat", "qwen-tts"), ("qwen-tts", "qwen-tts"), ("qwen-chat", "chatterbox"), ("chatterbox", "chatterbox")]


def test_a_turn_that_fails_can_be_told_from_another_reply_that_fails(client, gateway, group):
    chat, mara, teo = group
    first = client.say(chat, "Hi")["messages"][-1]
    gateway.down = {"qwen-chat"}
    now = client.post(f"/api/chats/{chat}/turn", json={"character_id": teo, "wait": True}).json()
    assert now["error"] and (now["speaker"], now["replacing"]) == (teo, None)
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert now["error"] and (now["speaker"], now["replacing"]) == (mara, first["id"])
    now = client.post(f"/api/chats/{chat}/stop").json()
    assert now["error"] is None and now["replacing"] is None and now["total"] == 2


def test_everyone_has_their_own_memory(client, gateway, group):
    chat, mara, teo = group
    gateway.answers = [answer(remember=[("Sam has a cat.", 0)]), answer(remember=[("Mara likes Sam.", 0)])]
    client.say(chat, "I'm Sam, and I have a cat")
    client.post(f"/api/chats/{chat}/turn", json={"character_id": teo, "wait": True})
    memories = lambda who: [m["text"] for m in client.get(f"/api/characters/{who}/memories").json()]
    assert memories(mara) == ["Sam has a cat."] and memories(teo) == ["Mara likes Sam."] and "Sam has a cat." not in prompt(gateway)
    assert client.post(f"/api/characters/{teo}/memories", json={"text": "It is a trap.", "chat_id": chat}).status_code == 201


def test_who_is_in_a_chat(client, gateway, group):
    chat, mara, teo = group
    lists = {c["name"]: [x["title"] for x in c["chats"]] for c in client.get("/api/characters").json()}
    assert lists == {"Mara": ["Bar", ""], "Teo": ["Bar", ""]}
    client.put(f"/api/chats/{chat}/action", json={"character_id": teo, "action": "leaving"})
    # The first one greets, as long as nothing has been said.
    client.put(f"/api/chats/{chat}", json={"title": "Bar", "greeting": "Hey"})
    assert client.put(f"/api/chats/{chat}", json={"title": "Bar", "greeting": "Hey", "characters": [teo, mara, teo]}).json()["characters"] == [teo, mara]
    assert said(client.get(f"/api/chats/{chat}/messages").json()) == [("Teo", "Hey")]
    client.say(chat, "Hi", character_id=mara)
    # Who leaves stays in the conversation, by name.
    gone = client.put(f"/api/chats/{chat}", json={"title": "Bar", "greeting": "Hey", "characters": [mara]}).json()
    assert gone["characters"] == [mara] and gone["actions"] == {}
    client.say(chat, "Alone at last")
    assert "Teo: Hey" in gateway.chats[-1]["messages"][1]["content"] and "Who else" not in prompt(gateway)
    for bad, status in (([], 422), (["nobody"], 404), ([str(i) for i in range(9)], 422)):
        assert client.put(f"/api/chats/{chat}", json={"characters": bad}).status_code == status
    assert client.get(f"/api/chats/{chat}").json()["title"] == "Bar"


def test_deleting_one_of_several(client, gateway, settings, group):
    chat, mara, teo = group
    client.put(f"/api/characters/{mara}", json={"name": "Mara", "voice": VOICE})
    hers = client.say(chat, "Hi")["messages"][-1]
    assert client.delete(f"/api/characters/{mara}").status_code == 204
    assert client.get(f"/api/chats/{chat}").json()["characters"] == [teo]
    messages = client.get(f"/api/chats/{chat}/messages").json()["messages"]
    assert (messages[-1]["name"], messages[-1]["audio"]) == ("Mara", True) and client.get(f"/api/chats/{chat}/messages/{hers['id']}/audio").content == WAV
    assert client.put(f"/api/chats/{chat}/messages/{hers['id']}/speech", json={"parts": [{"emotion": "joy"}]}).status_code == 200
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()  # someone else takes over
    assert said(now) == [(None, "Hi"), ("Teo", "Reply 2")]
    client.delete(f"/api/characters/{teo}")
    assert client.get(f"/api/chats/{chat}").status_code == 404 and not list(settings.outputs_dir.iterdir())


def test_a_system_message_from_before_there_were_groups(client, gateway):
    mara, teo = person(client, "Mara", system_message="You are {name}."), person(client, "Teo")
    chat = client.post(f"/api/characters/{mara}/chats", json={"characters": [mara, teo]}).json()["id"]
    client.say(chat, "Hi")
    assert "\n  - Teo\n" in prompt(gateway) and "Answer with JSON:" in prompt(gateway)
    assert {p["name"] for p in client.get("/api/system-message").json()["places"] if p["always"]} == {"others", "narrator", "attachments", "format"}


def test_the_summary_has_names_and_actions():
    mara, teo = ({"id": n.lower(), "actions": {}} | Profile(name=n).model_dump() for n in ("Mara", "Teo"))
    messages = [{"role": "user", "character_id": None, "name": None, "action": "sitting", "context": "It rains.", "text": "Hi"},
                {"role": "character", "character_id": "teo", "name": "Teo", "action": "", "context": None, "text": "Oh."}]
    asked = mind.summary_request(mara, "", messages, [teo])["messages"]
    assert "between Mara, Teo and another person" in asked[0]["content"]
    assert asked[1]["content"].endswith("(From here on, this was happening: It rains.)\n(The other person, from now on: sitting)\nThe other person: Hi\nTeo: Oh.")


def test_time_passes_between_characters():
    mara, teo = ({"id": n.lower()} | Profile(name=n).model_dump() for n in ("Mara", "Teo"))
    messages = [{"id": 1, "role": "character", "character_id": who, "name": who.title(), "action": "", "context": None, "text": "Hm.", "created": 0.0, "parts": [], "thought": "", "tools": []}
                for who in ("mara", "teo")]
    scene = Scene().model_dump() | {"actions": {}, "context": ""}
    last = lambda speaker, other, now, shown=messages: mind.reply_request(speaker, scene, [], "", shown, 0, [other], now)["messages"][-1]["content"]
    assert last(mara, teo, 60).endswith("Teo: Hm.") and last(mara, teo, 7200).endswith("Teo: Hm.\n(2 hours later: Thursday, 01 January 1970, 02:00)")
    assert last(teo, mara, 7200).startswith("(2 hours later:") and last(teo, mara, 60) == mind.GOES_ON
    assert last(mara, teo, 0, []) == f"(Thursday, 01 January 1970, 00:00)\n{mind.OPEN}"


# ---------------------------------------------------------------------- whom you are talking to


def test_the_model_finds_out_whom_you_mean(client, gateway, group):
    chat, mara, teo = group
    client.put(f"/api/chats/{chat}/context", json={"context": "The power is out."})
    client.put(f"/api/chats/{chat}/action", json={"character_id": mara, "action": "lighting a candle"})
    gateway.addressed = ["Teo", "Mara"]
    assert client.say(chat, "Hey Teo, seen any stars?")["messages"][-1]["name"] == "Teo"
    assert "You are Teo" in prompt(gateway) and len(gateway.chats) == 1
    asked = gateway.choosing[-1]
    assert asked["response_format"]["json_schema"]["schema"]["properties"]["characters"]["items"]["enum"] == ["Mara", "Teo", mind.EVERYONE]
    rules, question = (m["content"] for m in asked["messages"])
    assert "- Mara: Bartender\n- Teo: Astronomer" in rules
    assert "The other person: Hey Teo, seen any stars?" in question and "The power is out." in question and "- Mara: lighting a candle" in question
    now = client.say(chat, "Mara, what did Teo say?")
    assert now["messages"][-1]["name"] == "Mara" and now["speaker"] == mara and "Teo: Reply 1" in gateway.choosing[-1]["messages"][1]["content"]
    # Not when there is nothing to find out.
    client.say(chat, "You", character_id=teo)
    client.say(chat, "Nobody", reply=False)
    client.post(f"/api/chats/{chat}/turn", json={"wait": True})
    client.post(f"/api/chats/{chat}/reply", json={"wait": True})
    client.say(client.make(), "Hi")
    assert len(gateway.choosing) == 2


def test_finding_out_whom_you_mean_after_it_failed(client, gateway, group):
    chat, mara, teo = group
    client.say(chat, "Hi", character_id=mara)
    gateway.down = {"qwen-chat"}
    now = client.say(chat, "Teo?")
    assert now["error"] and now["speaker"] is None and now["total"] == 3
    gateway.down, gateway.addressed = set(), ["Teo"]
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert now["error"] is None and now["messages"][-1]["character_id"] == teo and now["total"] == 4
    # Another message before it is known: it is found out for both together.
    gateway.hold, gateway.addressed = {"qwen-chat"}, ["Mara"]
    client.post(f"/api/chats/{chat}/messages", json={"text": "And"})
    assert client.until(chat, "thinking")["speaker"] is None
    client.post(f"/api/chats/{chat}/messages", json={"text": "you, Mara?", "reply": False})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [m["text"] for m in now["messages"][-3:-1]] == ["And", "you, Mara?"] and now["messages"][-1]["character_id"] == mara
    assert "And\nThe other person: you, Mara?" in gateway.choosing[-1]["messages"][1]["content"]


def test_reading_who_is_meant():
    cast = [{"id": i, "name": n, "tagline": ""} for i, n in (("a", "Mara"), ("b", "Teo"), ("c", "Mara"))]
    read = lambda text: "".join(mind.read_addressees(text, cast))
    assert read('{"characters": ["Mara (2)"]}') == "c" and read('{"characters": ["teo", "Mara (1)", "Teo", "Ann"]}') == "ba"
    assert read('{"characters": ["(everyone)"]}') == "abc" and read('{"characters": ["Teo", "(everyone)"]}') == "bac"
    assert read("<think>Hm</think> teo.") == "b" and read('```json\n{"characters": "Teo"}\n```') == "b"
    assert all(read(text) == "" for text in ("", '{"characters": [1]}', '{"characters": null}', "[]", "I can't say"))


@pytest.fixture()
def three(client, group):
    chat, mara, teo = group
    ann = person(client, "Ann")
    client.put(f"/api/chats/{chat}", json={"characters": [mara, teo, ann]})
    return chat, mara, teo, ann


def test_several_answer_when_you_mean_several(client, gateway, three):
    chat, mara, teo, ann = three
    gateway.addressed = [["Ann", "Mara"], [mind.EVERYONE], "Teo"]
    now = client.say(chat, "Ann, Mara, are you coming?")
    assert [m["name"] for m in now["messages"]] == [None, "Ann", "Mara"] and now["next"] == [] and now["state"] == "idle"
    assert "You are Mara" in prompt(gateway) and "Ann: Reply 1" in heard(gateway)  # who comes later has heard the others
    assert [m["name"] for m in client.say(chat, "What do you all think?")["messages"]] == [None, "Mara", "Teo", "Ann"]
    assert [m["name"] for m in client.say(chat, "Teo?")["messages"]] == [None, "Teo"]
    assert len(gateway.choosing) == 3 and len(gateway.chats) == 6


def test_everyone_answers_when_you_say_so(client, gateway, three):
    chat, mara, teo, ann = three
    names = lambda now: [m["name"] for m in now["messages"]]
    assert names(client.say(chat, "Hi", everyone=True)) == [None, "Mara", "Teo", "Ann"]
    assert names(client.say(chat, "Teo first", everyone=True, character_id=teo)) == [None, "Teo", "Mara", "Ann"]
    assert names(client.say(chat, "Listen!", everyone=True, sender=teo)) == ["Teo", "Mara", "Ann"]  # not the one you speak for
    assert names(client.say(chat, "Never mind", everyone=True, reply=False)) == [None]
    assert gateway.choosing == []  # there was nothing to find out
    alone = client.make()
    assert len(client.say(alone, "Hi", everyone=True)["messages"]) == 2
    assert len(client.say(alone, "Hm", everyone=True, sender=client.owner(alone))["messages"]) == 1


def test_going_on_after_one_of_several_failed(client, gateway, three):
    chat, mara, teo, ann = three
    gateway.addressed, gateway.answers = [[mind.EVERYONE]], [answer("One"), "cut"]
    now = client.say(chat, "Hi all")
    assert now["error"] and (now["speaker"], now["next"], now["total"]) == (teo, [ann], 2)
    now = client.post(f"/api/chats/{chat}/turn", json={"character_id": now["speaker"], "wait": True}).json()
    assert [m["name"] for m in now["messages"]] == [None, "Mara", "Teo", "Ann"] and now["error"] is None
    # The first one fails, and is asked again as the answer to you.
    gateway.addressed, gateway.answers = [["Teo", "Ann"]], ["cut"]
    assert client.say(chat, "And you two?")["next"] == [ann]
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert [m["name"] for m in now["messages"][-3:]] == [None, "Teo", "Ann"]
    # After a message for nobody, nobody goes on.
    gateway.addressed, gateway.answers = [["Teo", "Ann"]], ["cut"]
    client.say(chat, "Well?")
    assert client.say(chat, "Never mind", reply=False)["next"] == []


def test_interrupting_several(client, gateway, three):
    chat, mara, teo, ann = three
    for i, name in ((mara, "Mara"), (teo, "Teo"), (ann, "Ann")):
        client.put(f"/api/characters/{i}", json={"name": name, "voice": VOICE})
    say = lambda text, **more: client.post(f"/api/chats/{chat}/messages", json={"text": text, **more})
    everyone = lambda now: [m["name"] or m["text"] for m in now["messages"]]
    gateway.hold, gateway.addressed = {"qwen-tts"}, [[mind.EVERYONE]]
    say("Hi all")
    assert client.until(chat, "speaking")["next"] == [teo, ann]
    client.post(f"/api/chats/{chat}/turn", json={"character_id": ann})  # comes first, and only once
    assert client.get(f"/api/chats/{chat}/messages").json()["next"] == [teo]
    gateway.hold = set()
    assert everyone(client.until(chat, "idle")) == ["Hi all", "Mara", "Ann", "Teo"]

    client.delete(f"/api/chats/{chat}/messages")
    gateway.hold, gateway.addressed = {"qwen-tts"}, [[mind.EVERYONE], "Ann"]
    say("Hi all")
    client.until(chat, "speaking")
    say("Only you, Ann")  # what you said last is what counts
    gateway.hold = set()
    assert everyone(client.until(chat, "idle")) == ["Hi all", "Mara", "Only you, Ann", "Ann"]

    client.delete(f"/api/chats/{chat}/messages")
    gateway.hold, gateway.addressed = {"qwen-tts"}, [[mind.EVERYONE]]
    say("Hi all")
    client.until(chat, "speaking")
    now = client.post(f"/api/chats/{chat}/stop").json()
    assert now["state"] == "idle" and now["next"] == [] and everyone(now) == ["Hi all", "Mara"]


# ---------------------------------------------------------------------- speaking for others


def test_speaking_for_a_character(client, gateway, group):
    chat, mara, teo = group
    client.put(f"/api/characters/{mara}", json={"name": "Mara", "tagline": "Bartender", "voice": VOICE, "temperament": {"sarcasm": 80}})
    gateway.addressed = ["Teo"]
    now = client.say(chat, "Teo, wake up!", sender=mara, action="knocking on his glass")
    first, reply = now["messages"]
    assert (first["role"], first["name"], first["yours"], first["action"], first["thought"]) == ("character", "Mara", True, "knocking on his glass", "")
    assert first["audio"] and first["parts"][0]["undertone"] == "sarcasm" and gateway.speech[0][0].startswith("/api/qwen-tts")  # in her voice
    assert (reply["name"], reply["yours"]) == ("Teo", False) and now["actions"] == {mara: "knocking on his glass"}
    assert heard(gateway).startswith("(") and "Mara: Teo, wake up!" in heard(gateway)  # to him it is like any other of hers
    asked = gateway.choosing[-1]
    assert asked["response_format"]["json_schema"]["schema"]["properties"]["characters"]["items"]["enum"] == ["Teo", mind.EVERYONE, mind.PERSON]
    assert 'which is by "Mara"' in asked["messages"][0]["content"] and "can be meant as well" in asked["messages"][0]["content"]

    # She takes it for something she said herself, and doesn't write it again.
    client.post(f"/api/chats/{chat}/turn", json={"character_id": mara, "wait": True})
    assert [m["role"] for m in gateway.chats[-1]["messages"][1:]] == ["user", "assistant", "user"] and "Teo, wake up!" in gateway.chats[-1]["messages"][2]["content"]

    # Said to you, nobody else answers it.
    gateway.addressed = [mind.PERSON]
    now = client.say(chat, "And who are you?", sender=mara)
    assert len(now["messages"]) == 1 and now["state"] == "idle" and now["error"] is None
    # Asking for a reply then answers it, and leaves what you wrote alone.
    gateway.addressed = ["Teo"]
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert [(m["name"], m["yours"]) for m in now["messages"][-2:]] == [("Mara", True), ("Teo", False)] and now["total"] == 5
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "Hi", "sender": "someone"}).status_code == 404


def test_speaking_for_the_only_character(client, gateway):
    chat = client.make()
    mara = client.owner(chat)
    now = client.say(chat, "I own this place.", sender=mara)
    assert [m["role"] for m in now["messages"]] == ["character"] and gateway.chats == gateway.choosing == []
    client.say(chat, "Nice place")  # she knows what she said
    assert "I own this place." in gateway.chats[-1]["messages"][2]["content"]
    # Saying it for her while she is thinking about it takes the place of her own reply.
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Whose is it?"})
    client.until(chat, "thinking")
    client.post(f"/api/chats/{chat}/messages", json={"text": "Mine.", "sender": mara})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [m["text"] for m in now["messages"][-2:]] == ["Whose is it?", "Mine."]


def test_the_narrator(client, gateway, group):
    chat, mara, teo = group
    client.say(chat, "Hi", character_id=mara)
    assert "narrator" not in prompt(gateway).lower()
    gateway.addressed = ["Teo"]
    now = client.say(chat, "The door flies open. Teo hides under the table.", sender="narrator")
    told, reply = now["messages"]
    assert (told["role"], told["character_id"], told["name"], told["yours"], told["audio"]) == ("narrator", None, None, True, False) and reply["name"] == "Teo"
    assert "[Narrator: The door flies open. Teo hides under the table.]" in heard(gateway) and "Take it as Teo's own" in prompt(gateway)
    assert "Choose the one who is told to do something" in gateway.choosing[-1]["messages"][0]["content"] and mind.PERSON not in gateway.choosing[-1]["response_format"]["json_schema"]["schema"]["properties"]["characters"]["items"]["enum"]
    assert "Narrator: The door flies open." in gateway.choosing[-1]["messages"][1]["content"]
    # Only to set the scene
    now = client.say(chat, "It gets dark.", sender="narrator", reply=False)
    assert len(now["messages"]) == 1
    assert client.post(f"/api/chats/{chat}/messages/{now['messages'][0]['id']}/speak").status_code == 409
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "x", "sender": "narrator", "action": "x"}).status_code == 422
    # With one character, it is that one who goes along.
    alone = client.make(system_message="You are {name}.")
    client.say(alone, "Mara falls asleep.", sender="narrator")
    assert "[Narrator: Mara falls asleep.]" in heard(gateway) and "# The narrator" in prompt(gateway) and len(gateway.choosing) == 1
    client.delete(f"/api/chats/{alone}/messages")
    client.say(alone, "Hi")
    assert "# The narrator" not in prompt(gateway)


def test_the_summary_names_the_narrator():
    mara = {"id": "mara", "actions": {}} | Profile(name="Mara").model_dump()
    messages = [{"role": "narrator", "character_id": None, "name": None, "action": "", "context": None, "text": "It rains."}]
    assert mind.summary_request(mara, "", messages)["messages"][1]["content"].endswith("Narrator: It rains.")


# ---------------------------------------------------------------------- actions that the model thinks up


def test_thinking_up_actions(client, gateway, group):
    chat, mara, teo = group
    client.put(f"/api/chats/{chat}/context", json={"context": "The power is out."})
    client.say(chat, "Hi", character_id=mara)
    act = lambda who=mara: client.post(f"/api/chats/{chat}/action", json={"character_id": who})
    gateway.answers = ['{"action": "Mara is lighting a candle."}', '{"action": "*looking for a torch*"}', '{"action": "sighing"}']
    assert act().json()["actions"] == {mara: "lighting a candle"}
    reply, asked = gateway.chats
    assert asked["messages"][0] == reply["messages"][0] and reply["messages"][1]["content"].startswith(asked["messages"][1]["content"])
    assert '"text": "Reply 1"' in asked["messages"][-2]["content"]  # the model has read most of it already
    assert "The power is out." in heard(gateway) and "write what Mara is doing from this moment on" in heard(gateway) and "Something new" not in heard(gateway)
    assert asked["response_format"]["json_schema"]["schema"]["required"] == ["action"]
    assert act().json()["actions"] == {mara: "looking for a torch"} and "isn't like any of these: lighting a candle\n" in heard(gateway)
    act()
    assert "isn't like any of these: lighting a candle; looking for a torch\n" in heard(gateway)
    now = client.get(f"/api/chats/{chat}/messages").json()
    assert now["total"] == 2 and [m["action"] for m in now["messages"]] == ["", ""] and now["actions"] == {mara: "sighing"}  # nobody said anything

    # It counts for the next reply, after which only the current one shouldn't come again.
    assert client.say(chat, "Well?", character_id=mara)["messages"][-1]["action"] == "sighing" and "- Mara: sighing" in heard(gateway)
    gateway.answers = ['{"action": "waiting"}', '{"action": ""}']
    act()
    assert "isn't like any of these: sighing\n" in heard(gateway)
    r = act()
    assert r.status_code == 502 and "couldn't think of an action" in r.json()["detail"] and client.get(f"/api/chats/{chat}").json()["actions"] == {mara: "waiting"}
    assert act("nobody").status_code == 404 and client.post("/api/chats/nope/action", json={"character_id": mara}).status_code == 404


def test_only_so_many_actions_are_ruled_out(client, gateway):
    chat = client.make()
    gateway.answers = [json.dumps({"action": f"step {i}"}) for i in range(rooms.MOST_TRIED + 2)]
    for _ in range(rooms.MOST_TRIED + 2):  # before anyone has said anything
        assert client.post(f"/api/chats/{chat}/action", json={"character_id": client.owner(chat)}).status_code == 200
    assert "step 0;" not in heard(gateway) and len(re.findall(r"step \d", heard(gateway))) == rooms.MOST_TRIED + 1  # the current one is also what she is doing


def test_reading_an_action():
    read = lambda text: mind.read_action(text, "Mara")
    assert read('{"action": "Mara leans\\n  back"}') == "leans back" and read("Mara: nodding") == "nodding" and read("Marathon training") == "Marathon training"
    assert read('{"action": "pouring \\"the good') == 'pouring "the good' and read('{"action": "Waits. Then sits."}') == "Waits. Then sits."
    assert len(read(json.dumps({"action": "x" * 900}))) == 500
    for bad in ("", "{}", '{"action": 3}', '{"act', "***"):
        with pytest.raises(mind.Unreadable):
            read(bad)


# ---------------------------------------------------------------------- what is happening


def test_what_is_happening_counts_until_it_changes(client, gateway, group):
    chat, mara, teo = group
    client.say(chat, "Hi", character_id=mara)
    assert "Current context" not in heard(gateway)
    client.put(f"/api/chats/{chat}/action", json={"action": "yawning"})
    now = client.put(f"/api/chats/{chat}/context", json={"context": " The fire alarm goes off. "}).json()
    assert now["context"] == "The fire alarm goes off." and now["actions"] == {"user": "yawning"}
    now = client.post(f"/api/chats/{chat}/turn", json={"character_id": mara, "wait": True}).json()
    assert [m["context"] for m in now["messages"]] == [None, None, "The fire alarm goes off."]
    words = heard(gateway)
    # An event that everyone is in the middle of, apart from what each of them does.
    assert "[Current context." in words and words.index("The fire alarm goes off.") < words.index("(What people are doing") < words.index("- The other person: yawning")
    assert "alarm" not in prompt(gateway)
    client.post(f"/api/chats/{chat}/turn", json={"character_id": teo, "wait": True})
    now = client.say(chat, "Out!", character_id=mara, context="Everyone is outside.")
    assert now["context"] == now["messages"][0]["context"] == "Everyone is outside."
    turns = [m["content"] for m in gateway.chats[-1]["messages"][1:]]
    # The model still knows when what happened, and what is over.
    assert turns[2] == f"{mind.GOES_ON}\n(From here on, this was happening: The fire alarm goes off.)"
    assert "(From here on, this was happening: Everyone is outside.)" in turns[-1] and "The fire alarm" not in turns[-1].partition("[Current context.")[2]
    now = client.say(chat, "Over", character_id=mara, context="")
    assert now["messages"][0]["context"] == "" and "(What was happening before is over.)" in heard(gateway) and "[Current context." not in heard(gateway)
    assert client.put(f"/api/chats/{chat}/context", json={"context": "x" * 4001}).status_code == 422
    assert client.put("/api/chats/nope/context", json={"context": "x"}).status_code == 404


def test_what_happened_once_is_only_recalled(client, gateway):
    chat = client.make()
    client.say(chat, "Hi", context="a" * 1000)
    client.say(chat, "Hi", context="b")
    everything = json.dumps(gateway.chats[-1]["messages"], ensure_ascii=False)
    assert "a" * mind.MAX_PAST + "…" in everything and "a" * (mind.MAX_PAST + 1) not in everything
    # The message where something began can go, and the next one has it then.
    first = client.get(f"/api/chats/{chat}/messages").json()["messages"][0]
    left = client.delete(f"/api/chats/{chat}/messages/{first['id']}").json()["messages"]
    assert [m["context"] for m in left] == ["a" * 1000, "b", None]
    client.delete(f"/api/chats/{chat}/messages")
    assert client.get(f"/api/chats/{chat}").json()["context"] == "b"  # like the actions, it is part of the setting


# ---------------------------------------------------------------------- files


def test_a_character_as_a_file(client, group):
    chat, mara, _ = group
    client.put(f"/api/characters/{mara}", json={"name": "Mara / Ünï", "personality": "Dry.", "voice": VOICE, "temperament": {"pride": 20}, "agent": True})
    picture = io.BytesIO()
    Image.new("RGB", (20, 10), (200, 30, 30)).save(picture, "PNG")
    client.put(f"/api/characters/{mara}/avatar", files={"image": ("a.png", picture.getvalue())})
    client.post(f"/api/characters/{mara}/memories", json={"text": "They met in Lisbon."})
    client.post(f"/api/characters/{mara}/memories", json={"text": "Only here.", "chat_id": chat})
    r = client.get(f"/api/characters/{mara}/export")
    assert r.headers["content-disposition"] == "attachment; filename*=UTF-8''Mara%20%C3%9Cn%C3%AF.character.json"
    file = r.json()
    assert (file["type"], file["version"], file["memories"]) == ("character", 1, [{"text": "They met in Lisbon.", "learned": False}])

    made = client.post("/api/characters/import", json=file).json()
    assert made["id"] != mara and len(made["chats"]) == 1 and made["avatar"]
    before = client.get(f"/api/characters/{mara}").json()
    assert {k: made[k] for k in Profile.model_fields} == {k: before[k] for k in Profile.model_fields}
    assert Image.open(io.BytesIO(client.get(f"/api/characters/{made['id']}/avatar").content)).size == (20, 10)
    again = client.get(f"/api/characters/{made['id']}/export").json()
    assert {**again, "avatar": ""} == {**file, "avatar": ""}

    count = len(client.get("/api/characters").json())
    assert client.post("/api/characters/import", json={"type": "character", "name": "By hand"}).status_code == 201
    for bad, status in (({"type": "scenario"}, 422), ({"version": 2}, 422), ({"avatar": "§"}, 400), ({"avatar": base64.b64encode(b"no picture").decode()}, 400),
                        ({"name": ""}, 422)):
        assert client.post("/api/characters/import", json=file | bad).status_code == status, bad
    assert len(client.get("/api/characters").json()) == count + 1  # nothing is left of those that failed


def test_a_scenario_as_a_file(client, gateway, group):
    chat, mara, teo = group
    client.put(f"/api/chats/{chat}", json={"title": "Bar", "situation": "A slow night.", "user": "Sam", "greeting": "Hey", "learns": "chat"})
    client.put(f"/api/chats/{chat}/action", json={"action": "sitting at the bar"})
    client.put(f"/api/chats/{chat}/context", json={"context": "The jukebox broke."})
    client.put(f"/api/chats/{chat}/action", json={"character_id": teo, "action": "sleeping"})
    client.post(f"/api/characters/{teo}/memories", json={"text": "The beer is off.", "chat_id": chat})
    gateway.answers = [answer(remember=[("Sam is loud.", 0)])]
    client.say(chat, "HELLO")
    r = client.get(f"/api/chats/{chat}/export")
    file = r.json()
    assert "Bar.scenario.json" in r.headers["content-disposition"] and "HELLO" not in r.text and "loud" not in r.text
    assert [(c["id"], c["name"], c["action"]) for c in file["characters"]] == [(mara, "Mara", ""), (teo, "Teo", "sleeping")] and (file["action"], file["context"]) == ("sitting at the bar", "The jukebox broke.")

    made = client.post("/api/chats/import", json=file)
    assert made.status_code == 201
    made = made.json()
    old = client.get(f"/api/chats/{chat}").json()
    assert made["id"] != chat and all(made[k] == old[k] for k in (*Scene.model_fields, "characters", "actions", "context"))
    assert said(client.get(f"/api/chats/{made['id']}/messages").json()) == [("Mara", "Hey")]
    known = [m["text"] for m in client.get(f"/api/characters/{teo}/memories", params={"chat_id": made["id"]}).json()]
    assert known == ["The beer is off."]


def test_a_scenario_finds_its_characters_by_name(client, group):
    chat, mara, teo = group
    scenario, saved = (client.get(f"/api/{path}/export").json() for path in (f"chats/{chat}", f"characters/{teo}"))
    client.delete(f"/api/characters/{teo}")
    r = client.post("/api/chats/import", json=scenario)
    assert r.status_code == 409 and "needs Teo" in r.json()["detail"]
    back = client.post("/api/characters/import", json=saved).json()["id"]
    assert client.post("/api/chats/import", json=scenario).json()["characters"] == [mara, back]
    # Two with one name need two of them.
    twins = {"type": "scenario", "characters": [{"name": "mara"}, {"name": "Mara"}]}
    assert client.post("/api/chats/import", json=twins).status_code == 409
    other = person(client, "Mara")
    assert set(client.post("/api/chats/import", json=twins).json()["characters"]) == {mara, other}
    assert client.post("/api/chats/import", json=twins | {"characters": [{"id": mara, "name": "Mara"}] * 2}).status_code == 422
    assert client.post("/api/chats/import", json=twins | {"characters": []}).status_code == 422


# ---------------------------------------------------------------------- from before


def test_a_database_from_before_there_were_groups(client, gateway, settings):
    chat = client.make(greeting="Hello.")
    client.say(chat, "Hi")
    db = sqlite3.connect(settings.data_dir / "characters.db")
    for table, column in (("messages", "character_id"), ("messages", "name"), ("messages", "action"), ("chats", "actions"), ("messages", "context"), ("chats", "context"), ("messages", "yours")):
        db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    db.execute("DROP TABLE guests")
    db.commit()
    db.close()
    with Client(create_app(settings, gateway)) as again:
        now = again.get(f"/api/chats/{chat}/messages").json()
        assert [m["yours"] for m in now["messages"]] == [False, True, False]
        assert [(m["character_id"], m["name"], m["action"]) for m in now["messages"]] == [(again.owner(chat), "Mara", ""), (None, None, ""), (again.owner(chat), "Mara", "")]
        assert now["actions"] == {} and now["context"] == "" and now["messages"][0]["context"] is None and again.say(chat, "Again")["error"] is None
        assert [m["role"] for m in gateway.chats[-1]["messages"][1:]] == ["user", "assistant", "user", "assistant", "user"]
