"""Several chats with one character: what they share and what they don't."""

import json
import sqlite3
import time

from conftest import WAV, Client, answer, part

from poly_character.app import create_app

VOICE = {"engine": "qwen-tts", "id": "ryan", "language": "English", "description": "Dry"}


def prompt(gateway, i=-1):
    return gateway.chats[i]["messages"][0]["content"]


def texts(rows):
    return [r["text"] for r in rows]


def test_each_chat_has_its_own_scene(client, gateway):
    bar = client.make(personality="Sarcastic.", situation="In a bar.", greeting="You again?")
    mara = client.owner(bar)
    ship = client.post(f"/api/characters/{mara}/chats", json={"title": " At sea ", "situation": "On a ship.", "style": "Like a pirate."}).json()
    assert ship["title"] == "At sea" and ship["state"] == "idle"
    client.say(ship["id"], "Ahoy")
    client.say(bar, "Hi")
    assert "On a ship." in prompt(gateway, 0) and "Like a pirate." in prompt(gateway, 0) and "In a bar." not in prompt(gateway, 0)
    assert "In a bar." in prompt(gateway) and "pirate" not in prompt(gateway) and "Ahoy" not in json.dumps(gateway.chats[-1])
    assert all("Sarcastic." in prompt(gateway, i) for i in (0, 1))
    [row] = client.get("/api/characters").json()
    assert [(c["id"], c["last"]["text"]) for c in row["chats"]] == [(bar, "Reply 2"), (ship["id"], "Reply 1")]  # the last one first

    # It changes from the next reply on; the greeting only before the conversation has begun.
    client.put(f"/api/chats/{bar}", json={"situation": "On the roof.", "greeting": "Boo"})
    client.say(bar, "And now?")
    assert "On the roof." in prompt(gateway) and texts(client.get(f"/api/chats/{bar}/messages").json()["messages"])[0] == "You again?"
    fresh = client.post(f"/api/characters/{mara}/chats", json={"greeting": "Hey"}).json()["id"]
    client.put(f"/api/chats/{fresh}", json={"greeting": "Boo"})
    assert texts(client.get(f"/api/chats/{fresh}/messages").json()["messages"]) == ["Boo"]
    assert client.put(f"/api/chats/{fresh}", json={"personality": "Another one"}).status_code == 422


def test_two_chats_at_the_same_time(client, gateway):
    one = client.make()
    two = client.post(f"/api/characters/{client.owner(one)}/chats", json={}).json()["id"]
    gateway.hold = {"qwen-chat"}
    for chat in (one, two):
        client.post(f"/api/chats/{chat}/messages", json={"text": f"Hi {chat}"})
    assert [c["state"] for c in client.get("/api/characters").json()[0]["chats"]] == ["thinking", "thinking"]
    client.post(f"/api/chats/{one}/stop")
    gateway.hold = set()
    assert client.until(two, "idle")["total"] == 2 and client.until(one, "idle")["total"] == 1


def test_memories_of_the_character_and_of_the_chat(client, gateway):
    one = client.make()
    mara = client.owner(one)
    two = client.post(f"/api/characters/{mara}/chats", json={"learns": "chat"}).json()["id"]
    gateway.answers = [answer(remember=[("Sam has a cat.", 0)])]
    assert client.say(one, "I have a cat")["messages"][1]["learned"] == ["Sam has a cat."]
    cat = client.memories(one)[0]
    assert cat["chat_id"] is None and cat["learned"]
    client.post(f"/api/characters/{mara}/memories", json={"text": "They are pirates.", "chat_id": two})

    # A chat that keeps to itself knows both, and can't change what counts everywhere.
    gateway.answers = [answer(remember=[("Sam has a parrot.", cat["id"])])]
    client.say(two, "I have a parrot")
    assert "Sam has a cat." in prompt(gateway) and "They are pirates." in prompt(gateway)
    parrot = client.memories(one)[-1]
    assert [(m["text"], m["chat_id"]) for m in client.memories(one)] == [("Sam has a cat.", None), ("They are pirates.", two), ("Sam has a parrot.", two)]
    # But what it learned itself.
    gateway.answers = [answer(remember=[("Sam's parrot is called Coco.", parrot["id"])])]
    client.say(two, "It is called Coco")
    assert [(m["text"], m["chat_id"]) for m in client.memories(one)][1:] == [("They are pirates.", two), ("Sam's parrot is called Coco.", two)]
    client.say(one, "Hello")
    assert "pirates" not in prompt(gateway) and "Coco" not in prompt(gateway)
    assert texts(client.get(f"/api/characters/{mara}/memories", params={"chat_id": one}).json()) == ["Sam has a cat."]

    # From the chat to the character. A new text alone doesn't move it.
    coco = client.memories(one)[-1]["id"]
    assert client.put(f"/api/characters/{mara}/memories/{coco}", json={"text": "Coco!"}).json()[-1]["chat_id"] == two
    assert client.put(f"/api/characters/{mara}/memories/{coco}", json={"text": "Coco!", "chat_id": None}).json()[-1]["chat_id"] is None

    # The chat's go with it.
    assert client.delete(f"/api/chats/{two}").status_code == 204
    assert texts(client.memories(one)) == ["Sam has a cat.", "Coco!"]
    assert client.get(f"/api/chats/{two}/messages").status_code == 404

    someone = client.make()
    assert client.post(f"/api/characters/{mara}/memories", json={"text": "x", "chat_id": someone}).status_code == 404


def test_starting_over_forgets_only_what_was_learned_there(client, gateway):
    one = client.make()
    two = client.post(f"/api/characters/{client.owner(one)}/chats", json={}).json()["id"]
    for chat, fact in ((one, "Sam has a cat."), (two, "Sam is tall.")):
        gateway.answers = [answer(remember=[(fact, 0)])]
        client.say(chat, "Hi")
    client.delete(f"/api/chats/{one}/messages")
    assert len(client.memories(one)) == 2
    client.delete(f"/api/chats/{one}/messages", params={"memories": True})
    assert texts(client.memories(one)) == ["Sam is tall."]


def test_a_chat_that_is_deleted_while_it_is_busy(client, gateway, settings):
    chat = client.make(voice=VOICE)
    mara = client.owner(chat)
    client.say(chat, "Hi")
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Hi"})
    assert client.delete(f"/api/chats/{chat}").status_code == 204 and not list(settings.outputs_dir.iterdir())
    assert client.get(f"/api/characters/{mara}").json()["chats"] == []


def test_the_temperament_colours_words_and_voice(client, gateway):
    chat = client.make(voice=VOICE, temperament={"sarcasm": 80, "joy": 0}, greeting="Hi.")
    assert client.get(f"/api/characters/{client.owner(chat)}").json()["temperament"] == {"sarcasm": 80}
    gateway.answers = [answer("We won!", "excitement")]
    greeting, _, reply = [*client.get(f"/api/chats/{chat}/messages").json()["messages"], *client.say(chat, "We won")["messages"]]
    assert greeting["parts"][0]["undertone"] == "sarcasm"
    assert (reply["parts"][0]["emotion"], reply["parts"][0]["undertone"], reply["parts"][0]["undertone_intensity"]) == ("excitement", "sarcasm", "moderate")
    assert "- sarcastic: 80" in prompt(gateway) and "Speak in an excited, enthusiastic tone, with an undertone of sarcasm." in gateway.speech[0][1]
    client.say(chat, "Again")
    assert "undertone" not in json.dumps(gateway.chats[-1]["messages"][1:])  # not something the model is asked for

    # Another temperament also shows in a greeting that nobody has answered yet.
    fresh = client.make(greeting="Hi.")
    client.put(f"/api/characters/{client.owner(fresh)}", json={"name": "Mara", "temperament": {"calm": 100}})
    assert client.get(f"/api/chats/{fresh}/messages").json()["messages"][0]["parts"][0]["undertone"] == "calm"


def test_changing_how_a_reply_sounds(client, gateway, settings):
    chat = client.make(voice=VOICE)
    gateway.answers = [answer(parts=[part("Oh, great.", "sarcasm"), part("Thanks.", pause=1)])]
    reply = client.say(chat, "A present!")["messages"][1]
    url = f"/api/chats/{chat}/messages/{reply['id']}"
    assert reply["voice"] == VOICE and reply["recorded"]
    old = list(settings.outputs_dir.glob("*/*.wav"))
    how = [{k: v for k, v in p.items() if k != "text"} for p in reply["parts"]]
    how[0] |= {"emotion": "joy", "intensity": "strong", "direction": "Beaming"}

    # The recording stays until there is a new one.
    gateway.down = {"qwen-tts"}
    assert client.put(f"{url}/speech", json={"parts": how}).status_code == 502
    now = client.get(f"/api/chats/{chat}/messages").json()["messages"][1]
    assert now["audio"] and now["parts"] == reply["parts"] and now["speech_error"] is None
    gateway.down = set()
    time.sleep(1.1)  # the names of the files have the second in them
    now = client.put(f"{url}/speech", json={"parts": how}).json()
    assert now["text"] == reply["text"] and now["parts"][0]["emotion"] == "joy" and now["parts"][1]["text"] == "Thanks." and now["recorded"] > reply["recorded"]
    assert "very joyful, happy tone. Beaming]Oh, great.[/style][pause 1000ms]Thanks." in gateway.speech[-1][1]
    [new] = settings.outputs_dir.glob("*/*.wav")
    assert [new] != old and client.get(f"{url}/audio").content == WAV
    client.put(f"{url}/speech", json={"parts": how})  # twice within a second
    assert client.get(f"{url}/audio").status_code == 200

    # Another voice, only for this message, which it keeps.
    other = {"engine": "chatterbox", "id": "default", "language": "en", "description": ""}
    now = client.put(f"{url}/speech", json={"parts": how, "voice": other}).json()
    assert now["voice"] == other and gateway.speech[-1][0].startswith("/api/chatterbox")
    assert client.put(f"{url}/speech", json={"parts": how}).json()["voice"] == other
    assert client.get(f"/api/characters/{client.owner(chat)}").json()["voice"] == VOICE
    # The character goes on from there as if it had said it that way.
    client.say(chat, "You like it?")
    assert '"emotion": "joy"' in gateway.chats[-1]["messages"][2]["content"] and gateway.speech[-1][0].startswith("/api/qwen-tts")

    assert "2 parts, not 1" in client.put(f"{url}/speech", json={"parts": how[:1]}).json()["detail"]
    assert client.put(f"{url}/speech", json={"parts": [how[0] | {"emotion": "wit"}, how[1]]}).status_code == 422
    mine = client.get(f"/api/chats/{chat}/messages").json()["messages"][0]["id"]
    assert client.put(f"/api/chats/{chat}/messages/{mine}/speech", json={"parts": how[:1]}).status_code == 409


def test_not_while_it_is_being_recorded(client, gateway):
    chat = client.make(voice=VOICE)
    gateway.hold = {"qwen-tts"}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Hi"})
    reply = client.until(chat, "speaking")["messages"][1]
    r = client.put(f"/api/chats/{chat}/messages/{reply['id']}/speech", json={"parts": [{"emotion": "joy"}]})
    assert r.status_code == 409 and "already" in r.json()["detail"]
    gateway.hold = set()
    assert client.until(chat, "idle")["messages"][1]["audio"] is True


def test_a_database_from_before_there_were_agents(client, gateway, settings):
    chat = client.make()
    client.say(chat, "Hi")
    db = sqlite3.connect(settings.data_dir / "characters.db")
    db.execute("ALTER TABLE messages DROP COLUMN tools")
    db.commit()
    db.close()
    with Client(create_app(settings, gateway)) as again:
        assert [m["tools"] for m in again.say(chat, "Hello")["messages"]] == [[], []] and again.get(f"/api/chats/{chat}/messages").json()["total"] == 4


MINE = {"engine": "qwen-tts", "id": "serena", "language": "Auto", "description": ""}


def test_a_voice_of_your_own(client, gateway):
    gateway.voices["qwen-tts"].append(("serena", "native"))
    chat = client.make()  # who has no voice
    mine, hers = client.say(chat, "Hello, *you*")["messages"]
    url = f"/api/chats/{chat}/messages"
    assert client.get("/api/me").json() == {"voice": None, "speak": False}
    assert "for yourself" in client.post(f"{url}/{mine['id']}/speak").json()["detail"]
    assert client.put("/api/me", json={"voice": MINE}).json() == {"voice": MINE, "speak": False}
    said = client.post(f"{url}/{mine['id']}/speak").json()
    assert said["audio"] and said["voice"] == MINE and "Hello, you" in gateway.speech[0][1] and "serena" in gateway.speech[0][1]
    assert client.get(f"{url}/{mine['id']}/audio").content == WAV
    assert client.post(f"{url}/{hers['id']}/speak").status_code == 409  # it is not the character's

    # In another mood, which changes nothing about what the character reads.
    said = client.put(f"{url}/{mine['id']}/speech", json={"parts": [{"emotion": "anger"}]}).json()
    assert said["parts"][0]["emotion"] == "anger" and "angry tone" in gateway.speech[1][1]
    client.say(chat, "And?")
    assert "Hello, *you*" in gateway.chats[-1]["messages"][1]["content"] and "anger" not in gateway.chats[-1]["messages"][1]["content"]
    assert len(gateway.speech) == 2  # only when asked


def test_your_messages_are_spoken_when_you_send_them(client, gateway):
    client.put("/api/me", json={"voice": MINE | {"id": "ryan"}, "speak": True})
    chat = client.make(voice=VOICE)
    gateway.hold = {"qwen-tts"}
    first = client.post(f"/api/chats/{chat}/messages", json={"text": "Hi"}).json()["messages"][0]
    now = client.until(chat, "speaking")
    assert now["recording"] == first["id"] and gateway.chats == []
    client.post(f"/api/chats/{chat}/messages", json={"text": "👍"})  # nothing to say out loud
    client.post(f"/api/chats/{chat}/messages", json={"text": "Bye"})
    gateway.hold = set()
    now = client.until(chat, "idle")
    assert [(m["text"], m["audio"]) for m in now["messages"]] == [("Hi", True), ("👍", False), ("Bye", True), ("Reply 1", True)]
    assert now["recording"] is None and now["error"] is None and len(gateway.speech) == 3 and len(gateway.chats) == 1

    # Another reply doesn't record yours again, and without a voice nothing is spoken.
    client.post(f"/api/chats/{chat}/reply", json={"wait": True})
    assert len(gateway.speech) == 4
    client.say(chat, "Hush", speak=False)
    assert len(gateway.speech) == 4
    # The character answers also when your voice fails, or when only you have one, which then stays loaded next to the chat model.
    gateway.down = {"qwen-tts"}
    mine, hers = client.say(client.make(), "Hi")["messages"]
    assert "not running" in mine["speech_error"] and hers["text"]
    gateway.down = set()
    gateway.gpu.clear()
    client.say(client.make(), "Hi")
    assert gateway.gpu == [("qwen-tts", "qwen-tts"), ("qwen-chat", "qwen-tts")]


def test_stopping_while_your_message_is_recorded(client, gateway):
    client.put("/api/me", json={"voice": MINE | {"id": "ryan"}, "speak": True})
    chat = client.make()
    gateway.hold = {"qwen-tts"}
    client.post(f"/api/chats/{chat}/messages", json={"text": "Hi"})
    client.until(chat, "speaking")
    now = client.post(f"/api/chats/{chat}/stop").json()
    assert (now["state"], now["recording"], now["total"]) == ("idle", None, 1)
    gateway.hold = set()
    now = client.post(f"/api/chats/{chat}/reply", json={"wait": True}).json()
    assert [m["audio"] for m in now["messages"]] == [True, False]


OLD = """
CREATE TABLE characters (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, avatar INTEGER, created REAL NOT NULL, updated REAL NOT NULL,
    summary TEXT NOT NULL DEFAULT '', summary_upto INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, parts TEXT, thought TEXT NOT NULL DEFAULT '', audio TEXT, speech_error TEXT, created REAL NOT NULL
);
CREATE INDEX messages_of ON messages(character_id, id);
CREATE TABLE memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    text TEXT NOT NULL, learned INTEGER NOT NULL DEFAULT 0, message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, created REAL NOT NULL
);
CREATE INDEX memories_of ON memories(character_id, id);
"""


def test_conversations_from_before_there_were_chats(gateway, settings):
    settings.data_dir.mkdir()
    (settings.outputs_dir / "Mara-m").mkdir(parents=True)
    (settings.outputs_dir / "Mara-m" / "1.wav").write_bytes(WAV)
    db = sqlite3.connect(settings.data_dir / "characters.db")
    db.executescript("PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;" + OLD)
    profile = {"name": "Mara", "tagline": "", "personality": "Sarcastic.", "backstory": "", "style": "Short.", "situation": "In a bar.", "user": "Sam",
               "greeting": "You again?", "voice": VOICE, "model": ""}
    old_part = {k: v for k, v in part("Hi!", "joy").items()}
    db.execute("INSERT INTO characters VALUES ('m', 'Mara', ?, NULL, 1, 1, 'They met.', 2)", (json.dumps(profile),))
    db.execute("INSERT INTO characters VALUES ('t', 'Teo', ?, NULL, 2, 2, '', 0)", (json.dumps({"name": "Teo"}),))
    for i, role, text, parts, audio in ((1, "character", "You again?", None, None), (2, "user", "Hi", None, None),
                                        (5, "character", "Hi!", json.dumps([old_part]), "Mara-m/1.wav")):
        db.execute("INSERT INTO messages VALUES (?, 'm', ?, ?, ?, '', ?, NULL, ?)", (i, role, text, parts, audio, i))
    db.execute("INSERT INTO memories VALUES (3, 'm', 'Sam has a cat.', 1, 5, 5)")
    db.execute("INSERT INTO memories VALUES (4, 'm', 'They met in Lisbon.', 0, NULL, 6)")
    db.commit()
    db.close()

    for _ in range(2):  # the second time there is nothing left to do
        with Client(create_app(settings, gateway)) as client:
            mara, teo = sorted(client.get("/api/characters").json(), key=lambda c: c["name"])
            [chat] = mara["chats"]
            assert mara["personality"] == "Sarcastic." and "situation" not in mara and len(teo["chats"]) == 1
            assert (chat["style"], chat["situation"], chat["user"], chat["greeting"], chat["learns"]) == ("Short.", "In a bar.", "Sam", "You again?", "character")
            said = client.get(f"/api/chats/{chat['id']}/messages").json()["messages"]
            assert [(m["id"], m["text"], m["audio"], m["learned"]) for m in said] == [
                (1, "You again?", False, []), (2, "Hi", False, []), (5, "Hi!", True, ["Sam has a cat."])]
            assert said[2]["parts"][0]["emotion"] == "joy" and said[2]["parts"][0]["undertone"] == "neutral" and said[2]["voice"] is None
            assert [(m["id"], m["chat_id"], m["learned"]) for m in client.memories(chat["id"])] == [(3, None, True), (4, None, False)]
            assert client.get(f"/api/chats/{chat['id']}/messages/5/audio").content == WAV
    with Client(create_app(settings, gateway)) as client:
        client.say(chat["id"], "How are you?")
        sent = gateway.chats[-1]["messages"]
        assert "They met." in sent[0]["content"] and "In a bar." in sent[0]["content"] and "You again?" not in json.dumps(sent[1:])
        client.delete(f"/api/chats/{chat['id']}/messages", params={"memories": True})
        assert texts(client.memories(chat["id"])) == ["They met in Lisbon."]
    copy = sqlite3.connect(settings.data_dir / "characters-before-chats.db")
    assert copy.execute("SELECT count(*) FROM messages WHERE character_id = 'm'").fetchone() == (3,)
    copy.close()
    check = sqlite3.connect(settings.data_dir / "characters.db")
    assert check.execute("PRAGMA foreign_key_check").fetchall() == [] and check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    check.close()
