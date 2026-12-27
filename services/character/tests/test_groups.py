"""What people do apart from what they say, and several characters in one chat."""

import base64
import io
import json
import sqlite3

import pytest
from conftest import WAV, Client, answer
from PIL import Image

from poly_character import mind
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
    assert "going on at this moment" not in heard(gateway)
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
    assert client.say(chat, "Go on")["messages"][-1]["character_id"] == teo  # the one who was asked last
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
    assert gateway.gpu == [("qwen-chat", "qwen-tts"), ("qwen-tts", "qwen-tts"), ("qwen-chat", "chatterbox"), ("chatterbox", "chatterbox")]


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
    assert {p["name"] for p in client.get("/api/system-message").json()["places"] if p["always"]} == {"others", "format"}


def test_the_summary_has_names_and_actions():
    mara, teo = ({"id": n.lower(), "actions": {}} | Profile(name=n).model_dump() for n in ("Mara", "Teo"))
    messages = [{"role": "user", "character_id": None, "name": None, "action": "sitting", "text": "Hi"},
                {"role": "character", "character_id": "teo", "name": "Teo", "action": "", "text": "Oh."}]
    asked = mind.summary_request(mara, "", messages, [teo])["messages"]
    assert "between Mara, Teo and another person" in asked[0]["content"]
    assert asked[1]["content"].endswith("(The other person, from now on: sitting)\nThe other person: Hi\nTeo: Oh.")


def test_time_passes_between_characters():
    mara, teo = ({"id": n.lower()} | Profile(name=n).model_dump() for n in ("Mara", "Teo"))
    messages = [{"id": 1, "role": "character", "character_id": who, "name": who.title(), "action": "", "text": "Hm.", "created": 0.0, "parts": [], "thought": "", "tools": []}
                for who in ("mara", "teo")]
    scene = Scene().model_dump() | {"actions": {}}
    last = lambda speaker, other, now, shown=messages: mind.reply_request(speaker, scene, [], "", shown, 0, [other], now)["messages"][-1]["content"]
    assert last(mara, teo, 60).endswith("Teo: Hm.") and last(mara, teo, 7200).endswith("Teo: Hm.\n(2 hours later: Thursday, 01 January 1970, 02:00)")
    assert last(teo, mara, 7200).startswith("(2 hours later:") and last(teo, mara, 60) == mind.GOES_ON
    assert last(mara, teo, 0, []) == f"(Thursday, 01 January 1970, 00:00)\n{mind.OPEN}"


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
    client.put(f"/api/chats/{chat}/action", json={"character_id": teo, "action": "sleeping"})
    client.post(f"/api/characters/{teo}/memories", json={"text": "The beer is off.", "chat_id": chat})
    gateway.answers = [answer(remember=[("Sam is loud.", 0)])]
    client.say(chat, "HELLO")
    r = client.get(f"/api/chats/{chat}/export")
    file = r.json()
    assert "Bar.scenario.json" in r.headers["content-disposition"] and "HELLO" not in r.text and "loud" not in r.text
    assert [(c["id"], c["name"], c["action"]) for c in file["characters"]] == [(mara, "Mara", ""), (teo, "Teo", "sleeping")] and file["action"] == "sitting at the bar"

    made = client.post("/api/chats/import", json=file)
    assert made.status_code == 201
    made = made.json()
    old = client.get(f"/api/chats/{chat}").json()
    assert made["id"] != chat and all(made[k] == old[k] for k in (*Scene.model_fields, "characters", "actions"))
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
    for table, column in (("messages", "character_id"), ("messages", "name"), ("messages", "action"), ("chats", "actions")):
        db.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    db.execute("DROP TABLE guests")
    db.commit()
    db.close()
    with Client(create_app(settings, gateway)) as again:
        now = again.get(f"/api/chats/{chat}/messages").json()
        assert [(m["character_id"], m["name"], m["action"]) for m in now["messages"]] == [(again.owner(chat), "Mara", ""), (None, None, ""), (again.owner(chat), "Mara", "")]
        assert now["actions"] == {} and again.say(chat, "Again")["error"] is None
        assert [m["role"] for m in gateway.chats[-1]["messages"][1:]] == ["user", "assistant", "user", "assistant", "user"]
