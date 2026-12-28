import io
import json

from conftest import WAV, answer, part, wav
from PIL import Image

VOICE = {"engine": "qwen-tts", "id": "ryan", "language": "English", "description": " Tired and husky "}


def test_characters(client):
    made = client.post("/api/characters", json={"name": "Mara", "personality": " Sarcastic. ", "chat": {"greeting": "What do you want?"}}).json()
    mara, [chat] = made["id"], made["chats"]
    got = client.get(f"/api/characters/{mara}").json()
    assert got["personality"] == "Sarcastic." and got["voice"] is None and got["avatar"] is None and got["temperament"] == {}
    [row] = client.get("/api/characters").json()
    assert row["chats"][0]["last"]["text"] == "What do you want?" and row["chats"][0]["state"] == "idle"
    assert client.put(f"/api/characters/{mara}", json={"name": "Mara"}).json()["personality"] == ""
    assert [m["text"] for m in client.get(f"/api/chats/{chat['id']}/messages").json()["messages"]] == ["What do you want?"]
    for bad in ({"name": " "}, {"name": "x", "colour": "red"}, {"name": "x", "voice": {"engine": "other", "id": "a"}},
                {"name": "x", "temperament": {"sarcasm": 101}}, {"name": "x", "temperament": {"wit": 10}}, {"name": "x", "situation": "This is up to the chat"}):
        assert client.post("/api/characters", json=bad).status_code == 422, bad
    assert client.delete(f"/api/characters/{mara}").status_code == 204
    assert client.get("/api/characters").json() == [] and client.get(f"/api/characters/{mara}").status_code == 404
    assert client.get(f"/api/chats/{chat['id']}").status_code == 404


def test_everything_answers_404_for_someone_unknown(client):
    for method, path in (("GET", "/memories"), ("GET", "/avatar"), ("DELETE", ""), ("GET", "")):
        assert client.request(method, "/api/characters/nobody" + path).status_code == 404, path
    assert client.post("/api/characters/nobody/chats", json={}).status_code == 404
    for method, path in (("GET", ""), ("DELETE", ""), ("GET", "/messages"), ("DELETE", "/messages"), ("POST", "/stop")):
        assert client.request(method, "/api/chats/nowhere" + path).status_code == 404, path
    assert client.put("/api/chats/nowhere", json={}).status_code == 404
    assert client.post("/api/chats/nowhere/messages", json={"text": "Hi"}).status_code == 404


def test_the_picture(client):
    mara = client.owner(client.make())
    data = io.BytesIO()
    Image.new("RGBA", (2000, 1000), (200, 30, 30, 128)).save(data, "PNG")
    assert client.put(f"/api/characters/{mara}/avatar", files={"image": ("a.png", data.getvalue())}).json()["avatar"]
    r = client.get(f"/api/characters/{mara}/avatar")
    assert r.headers["content-type"] == "image/webp" and Image.open(io.BytesIO(r.content)).size == (768, 384)
    assert client.put(f"/api/characters/{mara}/avatar", files={"image": ("a.png", b"no picture")}).status_code == 400
    assert client.delete(f"/api/characters/{mara}/avatar").json()["avatar"] is None
    assert client.get(f"/api/characters/{mara}/avatar").status_code == 404


def test_a_reply_with_a_voice(client, gateway, settings):
    mara = client.make(name="Mara: the/1st", voice=VOICE)
    gateway.answers = [answer(parts=[part("Oh, *how* original. 🙄", "sarcasm"), part("Rude.", direction="Hurt", pause=1.2)])]
    chat = client.say(mara, " You look terrible ")
    mine, hers = chat["messages"]
    assert chat["state"] == "idle" and mine["text"] == "You look terrible"
    assert hers["text"] == "Oh, *how* original. 🙄 Rude." and [p["emotion"] for p in hers["parts"]] == ["sarcasm", "neutral"] and hers["audio"] is True and hers["speech_error"] is None
    path, body = gateway.speech[0]
    assert path == "/api/qwen-tts/tts/control" and "tone.]Oh, how original.[/style][pause 1200ms][style: Hurt]Rude.[/style]" in body
    assert "Tired and husky" in body and "Tired and husky" in gateway.chats[0]["messages"][0]["content"]
    assert client.get(f"/api/chats/{mara}/messages/{hers['id']}/audio").content == WAV
    # Where the file manager looks, with the words next to it.
    [wav] = settings.outputs_dir.glob("*/*.wav")
    assert wav.parent.name.startswith("Mara-the-1st-") and wav.with_suffix(".txt").read_text(encoding="utf-8") == hers["text"]

    wav.unlink()  # in the file manager
    assert client.get(f"/api/chats/{mara}/messages").json()["messages"][1]["audio"] is False
    assert client.get(f"/api/chats/{mara}/messages/{hers['id']}/audio").status_code == 404
    assert client.post(f"/api/chats/{mara}/messages/{hers['id']}/speak").json()["audio"] is True
    assert client.post(f"/api/chats/{mara}/messages/{mine['id']}/speak").status_code == 409

    client.delete(f"/api/characters/{client.owner(mara)}")
    assert not list(settings.outputs_dir.iterdir())


def test_no_recording_when_nobody_wants_one(client, gateway):
    client.say(client.make(), "Hi")
    client.say(client.make(voice=VOICE), "Hi", speak=False)
    gateway.answers = [answer("👍")]
    client.say(client.make(voice=VOICE), "Hi")
    assert gateway.speech == []


def test_the_reply_stays_when_the_voice_fails(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.down = {"qwen-tts"}
    chat = client.say(mara, "Hi")
    assert chat["messages"][1]["text"] == "Reply 1" and "not running" in chat["messages"][1]["speech_error"] and chat["error"] is None
    gone = client.make(voice=VOICE | {"id": "deleted"})
    gateway.down = set()
    assert "no longer has the voice" in client.say(gone, "Hi")["messages"][1]["speech_error"]


def test_an_error_can_be_tried_again(client, gateway):
    mara = client.make()
    assert client.post(f"/api/chats/{mara}/reply", json={}).status_code == 409
    gateway.down = {"qwen-chat"}
    chat = client.say(mara, "Hi")
    assert "not running" in chat["error"] and len(chat["messages"]) == 1
    gateway.down = set()
    chat = client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()
    assert chat["error"] is None and [m["role"] for m in chat["messages"]] == ["user", "character"]


def test_a_reply_that_breaks_off(client, gateway):
    mara = client.make()
    gateway.answers = ["cut", '{"thought": "nothing else"}']
    assert "in the middle" in client.say(mara, "Hi")["error"]
    assert "no reply in it" in client.say(mara, "Hi")["error"]


def test_a_model_of_its_own(client, gateway):
    client.say(client.make(), "Hi")
    client.say(client.make(model=" owner/name-GGUF:Q4_K_M "), "Hi")
    assert "use_model" not in gateway.chats[0] and gateway.chats[1]["use_model"] == "owner/name-GGUF:Q4_K_M"


def test_a_system_message_of_its_own(client, gateway):
    usual = client.get("/api/system-message").json()
    assert usual["text"].startswith("You are {name}") and all(f"{{{p['name']}}}" in usual["text"] and p["description"] for p in usual["places"])
    mara = client.make(system_message=" You are {name}. {personality} ", personality="Kind.")
    client.say(mara, "Hi")
    assert gateway.chats[0]["messages"][0]["content"].startswith("You are Mara. # Personality\nKind.\n\nAnswer with JSON:") and "response_format" in gateway.chats[0]
    character = client.get(f"/api/characters/{client.owner(mara)}").json()
    assert character["system_message"] == "You are {name}. {personality}"
    client.put(f"/api/characters/{character['id']}", json={"name": "Mara"})
    client.say(mara, "Hi")
    assert "private online chat room" in gateway.chats[1]["messages"][0]["content"]


def test_the_system_message_for_all_characters(client, gateway):
    original = client.get("/api/system-message").json()["original"]
    mara, teo = client.make(), client.make(system_message="Only for Teo.")
    said = lambda: gateway.chats[-1]["messages"][0]["content"]  # noqa: E731
    changed = client.put("/api/system-message", json={"text": " You are {name}, a pirate. "}).json()
    assert changed["text"] == "You are {name}, a pirate." and changed["original"] == original
    client.say(mara, "Hi")
    assert said().startswith("You are Mara, a pirate.\n\nAnswer with JSON:")
    client.say(teo, "Hi")
    assert said().startswith("Only for Teo.")
    client.say(client.make(), "Hi")  # a new one, too
    assert "a pirate" in said()
    for back in ("", original):
        client.put("/api/system-message", json={"text": "Be brief."})
        assert client.put("/api/system-message", json={"text": back}).json()["text"] == original
    client.say(mara, "Hi")
    assert "private online chat room" in said()


def test_the_words_of_a_message_can_be_changed(client, gateway):
    mara = client.make()
    gateway.answers = [answer("I am form Bristol.")]
    question, reply = client.say(mara, "Where are you from?")["messages"]
    url = f"/api/chats/{mara}/messages"
    assert client.patch(f"{url}/{reply['id']}", json={"text": " I am from Bristol. "}).json()["text"] == "I am from Bristol."
    assert client.patch(f"{url}/{question['id']}", json={"text": "Where were you born?"}).json()["yours"]
    client.say(mara, "Nice")
    told = json.dumps(gateway.chats[-1]["messages"][1:])
    assert "from Bristol" in told and "form Bristol" not in told and "Where were you born?" in told
    assert client.patch(f"{url}/{reply['id']}", json={"text": " "}).status_code == 422
    assert client.patch(f"{url}/999", json={"text": "x"}).status_code == 404


def test_other_words_need_another_recording(client, gateway):
    mara = client.make(voice={"engine": "qwen-tts", "id": "ryan"})
    reply = client.say(mara, "Hi")["messages"][-1]
    assert reply["audio"]
    url = f"/api/chats/{mara}/messages/{reply['id']}"
    assert client.patch(url, json={"text": reply["text"]}).json()["audio"]  # nothing is different
    changed = client.patch(url, json={"text": "Something else"}).json()
    assert not changed["audio"] and changed["parts"][0] == reply["parts"][0] | {"text": "Something else"}
    assert client.get(f"{url}/audio").status_code == 404
    assert client.post(f"{url}/speak").json()["audio"]


def test_another_reply_forgets_what_the_first_one_learned(client, gateway):
    mara = client.make(greeting="Hello.")
    gateway.answers = [answer("Hi Sam", remember=[("The other person is called Sam.", 0)]), answer("Oh hi")]
    assert client.say(mara, "I'm Sam")["messages"][1]["learned"] == ["The other person is called Sam."]
    chat = client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()
    assert [m["text"] for m in chat["messages"]] == ["Hello.", "I'm Sam", "Oh hi"]
    assert client.memories(mara) == []


def test_the_old_reply_stays_until_there_is_another(client, gateway):
    mara = client.make()
    gateway.answers = [answer("Hi Sam", remember=[("The other person is called Sam.", 0)])]
    client.say(mara, "I'm Sam")
    texts = lambda chat: [m["text"] for m in chat["messages"]]
    # It fails.
    gateway.answers = ['{"thought": "nothing else"}']
    chat = client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()
    assert "no reply in it" in chat["error"] and texts(chat) == ["I'm Sam", "Hi Sam"]
    # You stop it.
    gateway.hold = {"qwen-chat"}
    assert client.post(f"/api/chats/{mara}/reply", json={}).json()["state"] == "thinking"
    chat = client.post(f"/api/chats/{mara}/stop").json()
    assert chat["state"] == "idle" and texts(chat) == ["I'm Sam", "Hi Sam"]
    assert [m["text"] for m in client.memories(mara)] == ["The other person is called Sam."]
    # It works, and the new one is written without knowing the old one.
    gateway.hold = set()
    gateway.answers = [answer("Sam? Nice", remember=[("The other person is called Sam.", 0)])]
    chat = client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()
    assert texts(chat) == ["I'm Sam", "Sam? Nice"] and chat["messages"][1]["learned"] == ["The other person is called Sam."]
    sent = json.dumps(gateway.chats[-1]["messages"])
    assert "Hi Sam" not in sent and "is called Sam" not in sent


def test_memories(client, gateway):
    mara = client.make()
    owner = client.owner(mara)
    [own] = client.post(f"/api/characters/{owner}/memories", json={"text": "They met in Lisbon."}).json()
    assert own["learned"] is False
    gateway.answers = [answer(remember=[("Sam has a cat.", own["id"]), ("they met in lisbon.", 0)])]
    client.say(mara, "I have a cat")
    memories = client.memories(mara)
    assert [m["text"] for m in memories] == ["They met in Lisbon.", "Sam has a cat."]  # it can't replace yours, or repeat one
    gateway.answers = [answer(remember=[("Sam's cat died.", memories[1]["id"])])]
    client.say(mara, "It died")
    # At the end, because it comes from this conversation, and the model would read all of it again if the start had changed.
    first, *_, last = (m["content"] for m in gateway.chats[-1]["messages"])
    assert f"{memories[1]['id']}. Sam has a cat." in last and "They met in Lisbon." in first and "Sam has a cat." not in first
    assert [m["text"] for m in client.memories(mara)] == ["They met in Lisbon.", "Sam's cat died."]

    client.put(f"/api/characters/{owner}/memories/{own['id']}", json={"text": "They met in Porto."})
    client.delete(f"/api/chats/{mara}/messages")
    assert len(client.memories(mara)) == 2
    client.delete(f"/api/chats/{mara}/messages", params={"memories": True})
    assert [m["text"] for m in client.memories(mara)] == ["They met in Porto."]
    assert client.delete(f"/api/characters/{owner}/memories/{own['id']}").json() == []
    assert client.delete(f"/api/characters/{owner}/memories/{own['id']}").status_code == 404


def test_a_message_while_it_thinks_is_answered_together(client, gateway):
    mara = client.make()
    gateway.hold = {"qwen-chat"}
    first = client.post(f"/api/chats/{mara}/messages", json={"text": "Hi"}).json()
    assert first["state"] == "thinking" and len(first["messages"]) == 1
    client.post(f"/api/chats/{mara}/messages", json={"text": "How are you?"})
    gateway.hold = set()
    chat = client.until(mara, "idle")
    assert [m["text"] for m in chat["messages"]] == ["Hi", "How are you?", "Reply 1"] and len(gateway.chats) == 1
    assert gateway.chats[0]["messages"][-1]["content"].endswith("Hi\nHow are you?")


def test_a_message_while_it_speaks_is_answered_after(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.hold = {"qwen-tts"}
    client.post(f"/api/chats/{mara}/messages", json={"text": "Hi"})
    chat = client.until(mara, "speaking")
    assert chat["messages"][-1]["text"] == "Reply 1" and not chat["messages"][-1]["audio"]
    client.post(f"/api/chats/{mara}/messages", json={"text": "Bye"})
    gateway.hold = set()
    chat = client.until(mara, "idle")
    assert [m["text"] for m in chat["messages"]] == ["Hi", "Reply 1", "Bye", "Reply 2"] and len(gateway.speech) == 2


def test_stop(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{mara}/messages", json={"text": "Hi"})
    chat = client.post(f"/api/chats/{mara}/stop").json()
    assert chat["state"] == "idle" and chat["error"] is None and len(chat["messages"]) == 1
    gateway.hold = {"qwen-tts"}
    client.post(f"/api/chats/{mara}/reply", json={})
    client.until(mara, "speaking")
    chat = client.post(f"/api/chats/{mara}/stop").json()
    assert len(chat["messages"]) == 2 and not chat["messages"][1]["audio"] and gateway.speech == []


def test_deleting_someone_who_is_writing(client, gateway):
    mara = client.make()
    gateway.hold = {"qwen-chat"}
    client.post(f"/api/chats/{mara}/messages", json={"text": "Hi"})
    assert client.delete(f"/api/characters/{client.owner(mara)}").status_code == 204 and client.get("/api/characters").json() == []


def test_messages(client):
    mara = client.make()
    for i in range(3):
        client.say(mara, f"Message {i}")
    page = client.get(f"/api/chats/{mara}/messages", params={"limit": 2}).json()
    assert page["total"] == 6 and [m["text"] for m in page["messages"]] == ["Message 2", "Reply 3"]
    older = client.get(f"/api/chats/{mara}/messages", params={"before": page["messages"][0]["id"], "limit": 1}).json()
    assert [m["text"] for m in older["messages"]] == ["Reply 2"]
    left = client.delete(f"/api/chats/{mara}/messages/{page['messages'][1]['id']}").json()
    assert left["total"] == 5 and left["messages"][-1]["text"] == "Message 2"
    assert client.post(f"/api/chats/{mara}/messages", json={"text": "  "}).status_code == 422


def test_a_long_conversation_is_summarized(client, gateway):
    mara = client.make()
    gateway.context = 19_000
    gateway.answers = [answer("x" * 7000) for _ in range(5)]
    for _ in range(5):
        client.say(mara, "y" * 2000)
    gateway.answers = ["They talked about x and y.", answer("Fine")]
    assert client.say(mara, "And now?")["messages"][-1]["text"] == "Fine"
    asked, reply = gateway.chats[-2:]
    assert "response_format" not in asked and "Mara: xxx" in asked["messages"][1]["content"]
    assert "They talked about x and y." in reply["messages"][0]["content"] and len(reply["messages"]) < 10
    client.say(mara, "Go on")
    assert len(gateway.chats) == 8  # not summarized again


def test_trying_a_voice(client, gateway):
    speech = {"voice": {"engine": "chatterbox", "id": "default"}, "parts": [{"text": "Really?", "emotion": "anger"}]}
    assert client.post("/api/speak", json=speech).content == WAV and "angry" in gateway.speech[0][1]
    two = client.post("/api/speak", json=speech | {"parts": [{"text": "Really?"}, {"text": "🙂"}, {"text": "No.", "pause": 1}]}).content
    assert len(two) == len(wav(0.1 + 1 + 0.1)) and len(gateway.speech) == 3
    assert client.post("/api/speak", json=speech | {"parts": [{"text": "🙂"}]}).status_code == 409
    gateway.down = {"chatterbox"}
    r = client.post("/api/speak", json=speech)
    assert r.status_code == 502 and "not running" in r.json()["detail"]


def test_speech_to_text(client, gateway):
    clip = {"audio": ("a.wav", WAV)}
    assert client.post("/api/transcribe", files=clip).json() == {"text": "Hello there."}
    speaker = client.owner(client.make(voice={"engine": "chatterbox", "id": "default"}))
    client.post("/api/transcribe", files=clip, data={"character_id": speaker})
    gateway.loaded["qwen-tts"] = ["base"]
    client.post("/api/transcribe", files=clip, data={"character_id": speaker})
    assert gateway.transcribed == ["qwen-tts", "chatterbox", "qwen-tts"]  # the one that is loaded wins
    gateway.down = {"qwen-tts", "chatterbox"}
    assert "neither is running" in client.post("/api/transcribe", files=clip).json()["detail"]


def test_it_never_holds_the_gpu(client):
    assert client.post("/api/unload?wait=true").json()["unloaded"] == [] and client.get("/api/health").json()["loaded"] == []


def test_conversations_survive_a_restart(client, gateway, settings):
    from fastapi.testclient import TestClient

    from poly_character.app import create_app

    mara = client.make(voice=VOICE)
    client.say(mara, "Hi")
    with TestClient(create_app(settings, gateway)) as again:
        assert [m["audio"] for m in again.get(f"/api/chats/{mara}/messages").json()["messages"]] == [False, True]
