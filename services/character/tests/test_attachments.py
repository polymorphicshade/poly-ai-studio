"""Files that come with a message, and what the narrator says before one."""

import json
import time

from conftest import answer, use

from poly_character import mind


def person(client, name):
    return client.post("/api/characters", json={"name": name}).json()["id"]


def gone(gateway):
    end = time.time() + 5
    while gateway.files and time.time() < end:
        time.sleep(0.01)
    return not gateway.files


# ---------------------------------------------------------------------- attachments


def test_a_character_looks_at_a_picture(client, gateway):
    chat = client.make()
    client.say(chat, "Hi")
    assert "# Attached files" not in gateway.chats[-1]["messages"][0]["content"]
    picture = client.upload()
    now = client.say(chat, "What do you make of this?", attachments=[picture])
    assert now["error"] is None and now["messages"][0]["attachments"][0]["name"] == "cat.png" and gateway.kept == {picture}
    system, *_, last = gateway.chats[-1]["messages"]
    before, shown, after = last["content"]
    assert "# Attached files" in system["content"] and before["text"].endswith("(Attached by The other person: cat.png)\n")
    assert shown == {"type": "image_url", "image_url": {"url": f"file://{picture}"}} and after["text"].startswith("\nWhat do you make of this?")
    client.say(chat, "And its tail?")  # it is still there
    assert shown in gateway.chats[-1]["messages"][3]["content"] and "\0" not in json.dumps(gateway.chats[-1], ensure_ascii=False)
    client.post(f"/api/chats/{chat}/action", json={"character_id": client.owner(chat)})  # also for thinking up what it does
    assert shown in gateway.chats[-1]["messages"][3]["content"]
    got = client.get(f"/api/files/{picture}")
    assert got.content == b"1234" and got.headers["content-type"] == "image/png" and "x-secret" not in got.headers


def test_a_document_is_text(client, gateway):
    chat = client.make(agent=True)
    gateway.answers = [[use("calculate", expression="1+1")], answer("It's two.")]
    client.say(chat, "Read this", attachments=[client.upload("letter.txt")])
    assert len(gateway.chats) == 2
    for request in gateway.chats:
        assert '(Attached by The other person: letter.txt)\n<document name="letter.txt">\nDear Mara\n</document>\n\nRead this' in request["messages"][1]["content"]


def test_files_without_words(client, gateway):
    chat = client.make(voice={"engine": "qwen-tts", "id": "ryan"})
    client.put("/api/me", json={"voice": {"engine": "qwen-tts", "id": "ryan"}, "speak": True})
    now = client.say(chat, "", attachments=[client.upload()], reply=False)
    assert now["error"] is None and now["messages"][0]["text"] == "" and not gateway.speech
    assert client.get(f"/api/chats/{chat}").status_code == 200 and client.get("/api/characters").json()[0]["chats"][0]["last"]["text"] == "cat.png"
    message = f"/api/chats/{chat}/messages/{now['messages'][0]['id']}"
    assert client.post(f"{message}/speak").status_code == client.put(f"{message}/speech", json={"parts": [{}]}).status_code == 409
    client.post(f"/api/chats/{chat}/reply", json={"wait": True})
    assert gateway.chats[-1]["messages"][1]["content"][1]["type"] == "image_url"
    for body in ({"text": " "}, {"text": "", "sender": "narrator", "attachments": [client.upload()]}, {"text": "x", "attachments": ["../../v1/models"]}):
        assert client.post(f"/api/chats/{chat}/messages", json=body).status_code == 422
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "x", "attachments": ["0" * 32]}).status_code == 400
    r = client.post("/api/files", files={"file": ("a.zip", b"PK")})
    assert r.status_code == 415 and r.json() == {"detail": "This file has no text"} and client.get(f"/api/files/{'0' * 32}").status_code == 404


def test_what_a_character_shows(client, gateway):
    mara, teo = person(client, "Mara"), person(client, "Teo")
    chat = client.post(f"/api/characters/{mara}/chats", json={"characters": [mara, teo]}).json()["id"]
    client.say(chat, "Look what I found", sender=mara, attachments=[client.upload()], character_id=teo)
    assert "(Attached by Mara: cat.png)" in json.dumps(gateway.chats[-1]["messages"][1]["content"])
    client.post(f"/api/chats/{chat}/turn", json={"character_id": mara, "wait": True})  # to herself, it comes before her words, in a turn that isn't hers
    turns = gateway.chats[-1]["messages"][1:]
    assert [(t["role"], isinstance(t["content"], list)) for t in turns[:2]] == [("user", True), ("assistant", False)]
    # Who is to answer is found out without looking at them.
    client.say(chat, "Whose is it?", attachments=[client.upload()])
    assert "The other person: (attached: cat.png) Whose is it?" in gateway.choosing[-1]["messages"][1]["content"]


def test_files_go_with_their_messages(client, gateway):
    chat, other = client.make(), client.make()
    picture = client.upload()
    said = [client.say(c, "Look", attachments=[picture])["messages"][0]["id"] for c in (chat, other)]
    client.delete(f"/api/chats/{chat}/messages/{said[0]}")
    assert picture in gateway.files  # the other one still has it
    gateway.down = {"qwen-chat"}
    client.delete(f"/api/chats/{other}/messages")
    gateway.down = set()
    assert picture in gateway.files
    client.delete(f"/api/chats/{chat}")  # the next chance
    assert gone(gateway)
    third = client.make()
    client.say(third, "Look", attachments=[client.upload()])
    client.delete(f"/api/characters/{client.owner(third)}")
    assert gone(gateway)


def test_a_file_that_is_gone(client, gateway):
    chat = client.make()
    client.say(chat, "Look", attachments=[client.upload()])
    gateway.files.clear()
    assert client.say(chat, "And?")["error"] is None and '"cat.png" is no longer there' in gateway.chats[-1]["messages"][1]["content"]


def test_a_long_document_makes_a_conversation_longer():
    mara = {"id": "mara", "name": "Mara", "agent": False}
    messages = [{"id": i, "role": "user", "character_id": None, "name": None, "action": "", "context": None, "text": "x" * 300, "created": i,
                 "attachments": [{"id": "a", "name": "a.txt"}] if i == 1 else []} for i in range(1, 6)]
    files = {"a": [{"type": "text", "text": "y" * 90_000}]}
    assert mind.weight(files["a"]) > mind.FULL_TOKENS
    assert mind.to_summarize(messages, mara, files=files) and not mind.to_summarize(messages, mara, mind.FULL_TOKENS + mind.weight(files["a"]), files)
    assert "(attached: a.txt) xxx" in mind.summary_request(mara | {"model": ""}, "", messages)["messages"][1]["content"]


# ---------------------------------------------------------------------- what the narrator says before


def test_what_is_in_brackets():
    assert mind.narration("[The lights go out.] Who's there?") == ("The lights go out.", "Who's there?")
    assert mind.narration("Hey [he waves], over here! [ It rains. ]") == ("he waves\nIt rains.", "Hey, over here!")
    assert mind.narration("[Mara [the bartender] nods.]") == ("Mara [the bartender] nods.", "")
    for plain in ("Hi", "See [this page](https://example.com)", "a [] b", "a [b", "b] a"):
        assert mind.narration(plain) == ("", plain)


def test_the_narrator_goes_first(client, gateway):
    chat = client.make()
    now = client.say(chat, "[The lights go out.] Who's there?", action="hiding")
    assert [(m["role"], m["text"]) for m in now["messages"]] == [("narrator", "The lights go out."), ("user", "Who's there?"), ("character", "Reply 1")]
    assert now["actions"] == {"user": "hiding"} and len(gateway.chats) == 1
    heard = gateway.chats[-1]["messages"][-1]["content"]
    assert "[Narrator: The lights go out.]\n(The other person, from now on: hiding)\nWho's there?" in heard
    # Nothing else: then it is the narrator's message
    now = client.say(chat, "[Mara lights a candle.]")
    assert [(m["role"], m["text"]) for m in now["messages"]] == [("narrator", "Mara lights a candle."), ("character", "Reply 2")]
    # What the narrator writes stays as it is
    assert client.say(chat, "It says [closed].", sender="narrator", reply=False)["messages"][0]["text"] == "It says [closed]."


def test_the_narrator_before_a_character_that_you_speak_for(client, gateway):
    chat = client.make()
    now = client.say(chat, "[She turns away.] I'm fine.", sender=client.owner(chat))
    assert [(m["role"], m["text"], m["yours"]) for m in now["messages"]] == [("narrator", "She turns away.", True), ("character", "I'm fine.", True)]
    assert not gateway.chats  # it was said to you
    now = client.say(chat, "[She holds out a photo.]", attachments=[client.upload()])
    assert [(m["role"], m["text"], len(m["attachments"])) for m in now["messages"][:2]] == [("narrator", "She holds out a photo.", 0), ("user", "", 1)]
