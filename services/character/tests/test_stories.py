"""Characters who play out a story by themselves."""

import json

import pytest

from poly_character import mind

VOICE = {"engine": "qwen-tts", "id": "ryan", "language": "English", "description": "Dry"}


def heard(gateway, i=-1):
    return gateway.chats[i]["messages"][-1]["content"]


def asked(gateway, i=-1):
    return gateway.directing[i]["messages"][1]["content"]


def options(gateway, i=-1):
    return gateway.directing[i]["response_format"]["json_schema"]["schema"]["properties"]["next"]["enum"]


def said(chat):
    return [(m["name"] or m["role"], m["text"]) for m in chat["messages"]]


def generate(client, chat, text="", **more):
    r = client.post(f"/api/chats/{chat}/generate", json={"text": text, "wait": True, **more})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture()
def group(client):
    mara, teo = (client.post("/api/characters", json={"name": n, "personality": p}).json()["id"] for n, p in (("Mara", "Secretly kind."), ("Teo", "Shy.")))
    return client.post(f"/api/characters/{mara}/chats", json={"characters": [mara, teo], "situation": "A bar at night."}).json()["id"], mara, teo


def test_a_story_plays_out(client, gateway, group):
    chat, mara, teo = group
    gateway.steps = [("The lights go out.", "Teo", "Teo is scared of the dark"), ("", "Mara", "Mara laughs at him"), ("The lights are back.", mind.THE_END, "")]
    now = generate(client, chat, " The power fails, and Teo panics ", length=4)
    assert said(now) == [("director", "The power fails, and Teo panics"), ("narrator", "The lights go out."), ("Teo", "Reply 1"), ("Mara", "Reply 2"), ("narrator", "The lights are back.")]
    assert [m["yours"] for m in now["messages"]] == [True, False, False, False, False] and (now["state"], now["story"], now["error"]) == ("idle", None, None)
    # Nobody knows what is to come, but each knows their own part.
    assert "The power fails" not in json.dumps(gateway.chats) and "[Narrator: The lights go out.]" in heard(gateway, 0)
    assert "Teo is scared of the dark" in heard(gateway, 0) and "Teo is scared" not in heard(gateway) and "Mara laughs at him" in heard(gateway)
    # The one who directs knows it all.
    rules = gateway.directing[0]["messages"][0]["content"]
    assert "- Mara: Secretly kind.\n- Teo: Shy." in rules and mind.THE_END not in rules
    assert "A bar at night." in asked(gateway) and "asked for:\nThe power fails, and Teo panics" in asked(gateway) and "Teo: Reply 1\nMara: Reply 2" in asked(gateway)
    assert [options(gateway, i) for i in range(3)] == [["Mara", "Teo"], ["Mara"], ["Teo", mind.THE_END]]
    assert gateway.choosing == []
    # An ordinary message after that is answered as always.
    client.say(chat, "Hi", character_id=mara)
    assert "A scene is playing out" not in heard(gateway) and "The power fails" not in heard(gateway) and len(gateway.directing) == 3


def test_it_takes_turns_when_the_model_cannot_tell(client, gateway, group):
    chat, mara, teo = group
    now = generate(client, chat, "They argue", length=3)
    assert [n for n, _ in said(now)] == ["director", "Mara", "Teo", "Mara"] and "last one" in asked(gateway) and len(gateway.directing) == 3
    # Without words, the last story goes on, and that is no message.
    now = generate(client, chat, length=1)
    assert [n for n, _ in said(now)][-1] == "Teo" and now["total"] == 5 and "asked for:\nThey argue" in asked(gateway)
    for length in (0, 101):
        assert client.post(f"/api/chats/{chat}/generate", json={"length": length}).status_code == 422
    assert client.post("/api/chats/nothing/generate", json={}).status_code == 404


def test_one_character_and_nothing_wanted(client, gateway):
    chat = client.make()
    now = generate(client, chat, length=2)
    assert [n for n, _ in said(now)] == ["Mara", "Mara"] and mind.NOTHING_ASKED in asked(gateway) and options(gateway, 0) == ["Mara"]


def test_you_can_step_in_and_stop_it(client, gateway, group):
    chat, mara, teo = group
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{chat}/generate", json={"text": "They argue", "length": 3})
    now = client.until(chat, "thinking")
    assert now["speaker"] is None and now["story"] == {"length": 3, "left": 3}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Stop it, Teo!", "character_id": teo})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [n for n, _ in said(now)] == ["director", "user", "Teo", "Mara", "Teo"] and "Stop it, Teo!" in asked(gateway) and gateway.choosing == []
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{chat}/generate", json={"text": "They make up"})
    now = client.post(f"/api/chats/{chat}/stop").json()
    assert (now["state"], now["story"], now["total"]) == ("idle", None, 6)
    gateway.hold = set()
    assert client.post(f"/api/chats/{chat}/reply", json={}).status_code == 409  # nobody knows about it
    message = now["messages"][-1]["id"]
    assert client.post(f"/api/chats/{chat}/messages/{message}/speak").status_code == 409


def test_after_an_error(client, gateway, group):
    chat, mara, teo = group
    gateway.down = {"qwen-chat"}
    now = generate(client, chat, "They argue", length=2)
    assert now["error"] and now["state"] == "idle" and now["story"] == {"length": 2, "left": 2} and now["total"] == 1
    gateway.down = set()
    now = generate(client, chat, length=now["story"]["left"])
    assert now["error"] is None and now["story"] is None and now["total"] == 3
    # Or something else: then it is over.
    gateway.down = {"qwen-chat"}
    generate(client, chat, length=2)
    gateway.down = set()
    now = client.say(chat, "Hi", character_id=mara)
    assert now["story"] is None and [n for n, _ in said(now)] == ["user", "Mara"]


def test_it_is_spoken_one_after_the_other(client, gateway, group):
    chat, mara, teo = group
    for who, name in ((mara, "Mara"), (teo, "Teo")):
        client.put(f"/api/characters/{who}", json={"name": name, "voice": VOICE})
    now = generate(client, chat, "They argue", length=2)
    assert [m["audio"] for m in now["messages"]] == [False, True, True] and len(gateway.speech) == 2
    assert {share for _, share in gateway.gpu} == {"qwen-tts"}


def test_reading_a_step():
    cast = [{"id": i, "name": n} for i, n in (("a", "Mara"), ("b", "Teo"))]
    read = lambda text, can_end=True: mind.read_step(text, cast, cast[1:], can_end)
    assert read('{"narration": "[Narrator: It  rains.]", "next": "teo", "cue": " He waits "}') == ("It rains.", "b", "He waits", False)
    assert read('{"narration": "", "next": "Mara", "cue": 3}') == ("", "", "", False)  # not her turn
    assert read(f'{{"next": "{mind.THE_END}"}}').end and not read(f'{{"next": "{mind.THE_END}"}}', False).end
    assert all(read(text) == mind.Step() for text in ("", "Teo", "[]", '{"next": "Te'))
