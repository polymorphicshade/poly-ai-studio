import base64
import io
import json
import threading
import time

from conftest import VOICE, Client, note, use
from PIL import Image

from poly_assistant.app import create_app


def system(request):
    return request["messages"][0]["content"]


def picture():
    out = io.BytesIO()
    Image.new("RGB", (900, 300), "red").save(out, "PNG")
    return out.getvalue()


# ---------------------------------------------------------------------- assistants


def test_an_assistant(client):
    ada = client.make(tagline=" Quick ", personality="Dry", temperament={"joy": 0, "sarcasm": 40, "neutral": 5}, voice=VOICE)
    made = client.get(f"/api/assistants/{ada}").json()
    assert (made["tagline"], made["temperament"], made["effort"], made["tools"], made["remembers"], made["avatar"]) == ("Quick", {"sarcasm": 40}, "high", True, True, None)
    assert client.put(f"/api/assistants/{ada}", json={"name": "Ada", "effort": "off"}).json()["voice"] is None
    assert client.put(f"/api/assistants/{ada}", json={"name": "Ada", "mood": "x"}).status_code == 422
    assert client.get(f"/api/assistants/{ada}/avatar").status_code == 404
    assert client.put(f"/api/assistants/{ada}/avatar", files={"image": ("a.png", picture())}).json()["avatar"]
    assert Image.open(io.BytesIO(client.get(f"/api/assistants/{ada}/avatar").content)).size == (768, 256)
    assert client.put(f"/api/assistants/{ada}/avatar", files={"image": ("a.png", b"no")}).status_code == 400
    bob = client.make(name="Bob")
    client.say(client.chat(ada), "Hi")
    assert [a["id"] for a in client.get("/api/assistants").json()["assistants"]] == [ada, bob]  # the one last talked to
    assert client.delete(f"/api/assistants/{ada}").status_code == 204
    assert client.get(f"/api/assistants/{ada}").status_code == 404 and client.get("/api/chats").json()["chats"] == []


def test_files_with_assistants(client):
    ada = client.make(instructions="Use grams.", effort="low")
    client.put(f"/api/assistants/{ada}/avatar", files={"image": ("a.png", picture())})
    client.post(f"/api/assistants/{ada}/memories", json={"text": "The person is called Kim."})
    r = client.get(f"/api/assistants/{ada}/export")
    assert r.headers["content-disposition"].endswith("Ada.assistant.json")
    copy = client.post("/api/assistants/import", json=r.json()).json()
    assert copy["id"] != ada and copy["instructions"] == "Use grams." and copy["effort"] == "low" and copy["avatar"]
    assert [(m["text"], m["learned"]) for m in client.get(f"/api/assistants/{copy['id']}/memories").json()] == [("The person is called Kim.", False)]
    # A character starts to work.
    mara = {"type": "character", "name": "Mara", "personality": "Proud", "temperament": {"pride": 50}, "voice": VOICE, "system_message": "You are {name}.", "agent": False,
            "memories": [{"text": "Kim owes her money.", "learned": True}], "avatar": base64.b64encode(picture()).decode()}
    made = client.post("/api/assistants/import", json=mara).json()
    assert (made["name"], made["personality"], made["tools"], made["voice"]["id"]) == ("Mara", "Proud", False, "ryan") and made["avatar"] and "system_message" not in made
    assert client.get(f"/api/assistants/{made['id']}/memories").json()[0]["learned"]
    for bad in ({"type": "scenario"}, {"type": "assistant", "name": ""}, mara | {"what": 1}):
        assert client.post("/api/assistants/import", json=bad).status_code == 422
    assert client.post("/api/assistants/import", json=mara | {"avatar": "?"}).status_code == 400


# ---------------------------------------------------------------------- replies


def test_a_reply(client, gateway):
    ada = client.make(personality="Dry humour", backstory="Built in Turin", instructions="Give amounts in grams.", temperament={"sarcasm": 40}, tagline="Kitchen help")
    chat = client.chat(ada)
    events = client.events("POST", f"/api/chats/{chat}/messages", text="How much flour?", utc_offset=60)
    assert [e["type"] for e in events] == ["start", "reasoning", "content", "content", "done", "state", "update"]
    reply = events[-1]["message"]
    assert (reply["role"], reply["content"], reply["reasoning"], reply["status"], reply["audio"], reply["chat_id"]) == ("assistant", "Reply 1", "Hm.", "done", False, chat)
    assert reply["stats"] == {"tokens": 10, "tokens_per_second": 50.0, "context_used": 100}
    (request,) = gateway.chats
    assert "personal assistant" in system(request) and system(request).index("grams") < system(request).index("Dry humour") < system(request).index("Turin") < system(request).index("sarcastic: 40")
    assert "# What you remember" not in system(request) and "{" not in system(request)
    assert request["messages"][1]["content"].endswith(")\nHow much flour?") and request["reasoning_effort"] == "high" and request["temperature"] == 1.0
    assert [t["function"]["name"] for t in request["tools"]] == ["web_search", "calculate"] and "use_model" not in request
    assert client.get(f"/api/chats/{chat}").json()["title"] == "How much flour?"

    # How it is written, for one message or for all of them
    client.say(chat, "And water?", effort="off", tools=False)
    assert gateway.chats[1]["reasoning_effort"] == "off" and gateway.chats[1]["temperature"] == 0.7 and "tools" not in gateway.chats[1]
    assert [m["content"] for m in gateway.chats[1]["messages"][2:]] == ["Reply 1", "And water?"]  # the same moment, so no other time
    client.put(f"/api/assistants/{ada}", json={"name": "Ada", "effort": "low", "tools": False, "model": "a/b"})
    client.say(chat, "Thanks")
    assert gateway.chats[2]["reasoning_effort"] == "low" and "tools" not in gateway.chats[2] and gateway.chats[2]["use_model"] == gateway.noting[2]["use_model"] == "a/b"
    # What the model has read before stays as it was, so that it doesn't have to read it again.
    assert gateway.chats[2]["messages"][1:4] == gateway.chats[1]["messages"][1:] and gateway.noting[1]["messages"][:4] == gateway.chats[1]["messages"]


def test_what_the_app_knows(client, gateway):
    chat = client.chat(client.make())
    client.say(chat, "What next?", context="The timer has 4 minutes left.")
    last = gateway.chats[0]["messages"][-1]["content"]
    assert last.index("What next?") < last.index("The timer has 4 minutes left.")
    client.say(chat, "And now?")
    assert "timer" not in json.dumps(gateway.chats[1]) and "timer" not in json.dumps(client.messages(chat))


def test_a_chat_in_one_request(client, gateway):
    ada = client.make(greeting="Hello! What are we cooking?")
    reply = client.post(f"/api/assistants/{ada}/messages", json={"text": "Bread", "stream": False}).json()
    chat = client.get(f"/api/chats/{reply['chat_id']}").json()
    assert [m["content"] for m in chat["messages"]] == ["Hello! What are we cooking?", "Bread", "Reply 1"] and chat["title"] == "Bread" and chat["assistant_id"] == ada
    turns = gateway.chats[0]["messages"]
    assert [t["role"] for t in turns] == ["system", "user", "assistant", "user"] and turns[1]["content"].endswith("(The chat is open.)")
    assert client.post("/api/assistants/nobody/messages", json={"text": "Hi"}).status_code == 404
    assert client.post(f"/api/assistants/{ada}/messages", json={"text": " "}).status_code == 400
    # A greeting isn't an answer to anything.
    empty = client.chat(ada)
    assert client.post(f"/api/chats/{empty}/regenerate").status_code == 400 and client.messages(empty)[0]["role"] == "assistant"


def test_tools(client, gateway):
    chat = client.chat(client.make())
    gateway.answers = [[use("web_search", query="flour"), use("calculate", expression="2*3")], [use("calculate", expression="6*7")], "It is 42."]
    events = client.events("POST", f"/api/chats/{chat}/messages", text="Look it up")
    assert [e["type"] for e in events if e["type"] in ("step", "tool")] == ["step", "tool", "tool", "step", "tool"]
    reply = events[-1]["message"]
    assert reply["content"] == "It is 42." and [[c["name"] for c in s["calls"]] for s in reply["steps"]] == [["web_search", "calculate"], ["calculate"]]
    assert [c["id"] for s in reply["steps"] for c in s["calls"]] == ["call_0", "call_1", "call_2"] and reply["steps"][0]["calls"][0]["result"] == 'Result of {"query": "flour"}'
    assert reply["steps"][0]["content"] == "Let me see." and reply["stats"]["tokens"] == 30
    last = gateway.chats[2]["messages"]
    assert [m["role"] for m in last[2:]] == ["assistant", "tool", "tool", "assistant", "tool"] and last[2]["reasoning_content"] == "Hm."
    # Later, it still knows what it found.
    client.say(chat, "Sure?")
    turns = gateway.chats[3]["messages"]
    assert [m["role"] for m in turns[2:]] == ["assistant", "tool", "tool", "assistant", "tool", "assistant", "user"] and "reasoning_content" not in turns[2]


def test_tools_come_to_an_end(client, gateway):
    chat = client.chat(client.make())
    gateway.answers = [[use("calculate", expression="1")]] * 20
    reply = client.say(chat, "Go")
    assert len(gateway.chats) == 13 and gateway.chats[-1]["tool_choice"] == "none" and "tool_choice" not in gateway.chats[-2]
    assert reply["content"] == "Let me see." and len(reply["steps"]) == 12


def test_stopping_and_following(client, gateway):
    chat = client.chat(client.make(voice=VOICE))
    gateway.hold = {"reply"}
    sender = threading.Thread(target=lambda: client.events("POST", f"/api/chats/{chat}/messages", text="Hi"))
    sender.start()
    client.until(chat, "writing")
    while client.messages(chat)[-1]["content"] != "Reply":
        time.sleep(0.01)
    assert client.get(f"/api/chats/{chat}").json()["running"] and client.get("/api/chats").json()["chats"][0]["state"] == "writing"
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "?"}).status_code == 409 == client.post(f"/api/chats/{chat}/regenerate").status_code
    followed = []
    follower = threading.Thread(target=lambda: followed.extend(client.events("GET", f"/api/chats/{chat}/stream")))
    follower.start()
    time.sleep(0.1)
    stopped = client.post(f"/api/chats/{chat}/stop").json()["stopped"]
    sender.join()
    follower.join()
    assert (stopped["status"], stopped["content"]) == ("stopped", "Reply") and [e["type"] for e in followed] == ["start", "done"]
    assert followed[0]["message"]["content"] == "Reply" and not gateway.noting and not gateway.speech
    assert client.get(f"/api/chats/{chat}/stream").status_code == 204 and client.post(f"/api/chats/{chat}/stop").json() == {"stopped": None}


def test_errors(client, gateway):
    chat = client.chat(client.make(tools=False))
    gateway.down = {"qwen-chat"}
    reply = client.say(chat, "Hi")
    assert reply["status"] == "error" and "not running" in reply["error"]
    gateway.down = set()
    again = client.post(f"/api/chats/{chat}/regenerate", json={"stream": False}).json()
    assert again["status"] == "done" and again["versions"] == [again["id"]] and len(client.messages(chat)) == 2  # nothing is left of the one that failed
    for method, path in (("GET", ""), ("DELETE", ""), ("POST", "/stop"), ("POST", "/messages"), ("GET", "/export"), ("GET", "/stream")):
        assert client.request(method, f"/api/chats/nothing{path}", **({"json": {"text": "x"}} if path == "/messages" else {})).status_code == 404


def test_versions(client, gateway):
    chat = client.chat(client.make())
    first = client.say(chat, "One")
    second = client.post(f"/api/chats/{chat}/regenerate", json={"stream": False}).json()
    assert second["versions"] == [first["id"], second["id"]]
    one = client.messages(chat)[0]
    client.say(chat, "Two", edit_of=one["id"])
    assert [m["content"] for m in client.messages(chat)] == ["Two", "Reply 3"] and "One" not in json.dumps(gateway.chats[2])
    assert client.post(f"/api/chats/{chat}/messages", json={"text": "x", "edit_of": first["id"]}).status_code == 400
    back = client.post(f"/api/chats/{chat}/version", json={"message_id": one["id"]}).json()
    assert [m["content"] for m in back["messages"]] == ["One", "Reply 2"]
    assert client.post(f"/api/chats/{chat}/version", json={"message_id": 999}).status_code == 404
    everything = client.get(f"/api/chats/{chat}/export?format=json").json()
    assert len(everything["messages"]) == 5 and everything["current"] == [m["id"] for m in back["messages"]]
    text = client.get(f"/api/chats/{chat}/export").text
    assert text.startswith("# One\n") and "## You\n\nOne\n\n## Ada\n\nReply 2" in text


def test_finding_chats(client, gateway):
    ada, bob = client.make(), client.make(name="Bob")
    a, b = client.chat(ada), client.chat(bob)
    gateway.answers = ["Use strong FLOUR", "Hm"]
    client.say(a, "Bread")
    client.say(b, "Cake")
    found = client.get("/api/chats?q=flour").json()["chats"]
    assert [c["id"] for c in found] == [a] and "FLOUR" in found[0]["match"]["snippet"]
    assert [c["id"] for c in client.get(f"/api/chats?assistant_id={bob}").json()["chats"]] == [b] and client.get(f"/api/chats?q=flour&assistant_id={bob}").json()["chats"] == []
    assert client.patch(f"/api/chats/{b}", json={"title": "Sweets"}).json()["title"] == "Sweets"
    assert client.delete(f"/api/chats/{b}").status_code == 204 and len(client.get("/api/chats").json()["chats"]) == 1


# ---------------------------------------------------------------------- memory


def test_it_remembers_from_one_chat_to_the_next(client, gateway):
    ada = client.make()
    chat = client.chat(ada)
    gateway.notes = [note("The person is called Kim.", "Kim is allergic to nuts.")]
    reply = client.say(chat, "I'm Kim, and no nuts please")
    assert reply["learned"] == ["The person is called Kim.", "Kim is allergic to nuts."]
    asked = gateway.noting[0]
    assert "remember" in asked["messages"][-1]["content"] and asked["messages"][-2]["content"] == "Reply 1" and asked["tool_choice"] == "none" and asked["reasoning_effort"] == "off"
    assert "mood" not in asked["response_format"]["json_schema"]["schema"]["properties"]  # nobody says it out loud
    first, second = client.get(f"/api/assistants/{ada}/memories").json()
    assert first["learned"] and first["chat_id"] == chat and first["message_id"] == reply["id"]
    # In the same chat it knows it anyway. The next one is told.
    client.say(chat, "Bread?")
    assert "Kim." not in system(gateway.chats[1]) and f"{second['id']}. Kim is allergic to nuts." in gateway.noting[1]["messages"][-1]["content"]
    other = client.chat(ada)
    gateway.notes = [note(("Kim is allergic to peanuts.", second["id"]), "the person is called kim.", forget=[first["id"]])]
    client.say(other, "Only peanuts, actually")
    assert f"{first['id']}. The person is called Kim.\n{second['id']}. Kim is allergic to nuts." in system(gateway.chats[2])
    assert [m["text"] for m in client.get(f"/api/assistants/{ada}/memories").json()] == ["Kim is allergic to peanuts."]


def test_what_you_wrote_stays(client, gateway):
    ada = client.make()
    mine = client.post(f"/api/assistants/{ada}/memories", json={"text": " Kim lives in Oslo. "}).json()
    assert mine["text"] == "Kim lives in Oslo." and not mine["learned"]
    gateway.notes = [note(("Kim lives in Bergen.", mine["id"]), forget=[mine["id"]])]
    client.say(client.chat(ada), "I moved to Bergen")
    path = f"/api/assistants/{ada}/memories"
    assert [m["text"] for m in client.get(path).json()] == ["Kim lives in Oslo.", "Kim lives in Bergen."]
    assert client.put(f"{path}/{mine['id']}", json={"text": "Kim likes Oslo."}).json()["text"] == "Kim likes Oslo."
    assert client.delete(f"{path}/{mine['id']}").status_code == 204 and client.delete(f"{path}/{mine['id']}").status_code == 404
    # One that doesn't take notes isn't even asked.
    quiet = client.make(remembers=False)
    client.post(f"/api/assistants/{quiet}/memories", json={"text": "Kim is tall."})
    before = len(gateway.noting)
    client.say(client.chat(quiet), "Hi")
    assert len(gateway.noting) == before and "Kim is tall." in system(gateway.chats[-1])


def test_taking_something_back(client, gateway):
    ada = client.make()
    chat = client.chat(ada)
    path = f"/api/assistants/{ada}/memories"
    gateway.notes = [note("The person is called Kim."), note("The person is called Tim.")]
    client.say(chat, "I'm Kim")
    client.say(chat, "I'm Tim", edit_of=client.messages(chat)[0]["id"])
    assert [m["text"] for m in client.get(path).json()] == ["The person is called Tim."]
    client.post(f"/api/chats/{chat}/regenerate", json={"stream": False})
    assert client.get(path).json() == []
    # What it learned outlives the chat, but not a message you take back.
    gateway.notes = [note("The person sings.")]
    client.say(chat, "I sing")
    client.delete(f"/api/chats/{chat}")
    assert [(m["text"], m["chat_id"]) for m in client.get(path).json()] == [("The person sings.", None)]


def test_going_on_before_it_is_over(client, gateway):
    """The next message doesn't wait for the notes and the voice."""
    ada = client.make(voice=VOICE)
    chat = client.chat(ada)
    gateway.hold = {"notes"}
    events = []
    first = threading.Thread(target=lambda: events.extend(client.events("POST", f"/api/chats/{chat}/messages", text="One")))
    first.start()
    client.until(chat, "remembering")
    gateway.hold = set()
    gateway.notes = [note("Late"), note("In time")]
    gateway.hold = {"speech"}
    client.until(chat, "speaking")
    sender = threading.Thread(target=lambda: client.say(chat, "Two"))
    sender.start()
    first.join()
    assert events[-1] == {"type": "state", "state": "speaking"}
    client.until(chat, "speaking")
    gateway.hold = set()
    sender.join()
    assert [(m["content"], m["audio"]) for m in client.messages(chat)] == [("One", False), ("Reply 1", False), ("Two", False), ("Reply 2", True)]


# ---------------------------------------------------------------------- the voice


def test_the_voice(client, gateway, settings):
    ada = client.make(voice=VOICE, temperament={"sarcasm": 80})
    chat = client.chat(ada)
    gateway.answers = ["Here **you** go:\n\n```py\nprint(1)\n```\n\nDone."]
    gateway.notes = [note(emotion="joy", direction="Warm, unhurried")]
    events = client.events("POST", f"/api/chats/{chat}/messages", text="Code please")
    assert [e.get("state") or e["type"] for e in events[4:]] == ["done", "remembering", "update", "speaking", "update"]
    assert not events[-3]["message"]["audio"] and events[-3]["message"]["mood"]["emotion"] == "joy"
    reply = events[-1]["message"]
    assert reply["audio"] is True and reply["voice"]["id"] == "ryan" and reply["recorded"] and reply["mood"]["undertone"] == "sarcasm"
    path, said = gateway.speech[0]
    assert path == "/api/qwen-tts/tts/control" and "joyful, happy tone" in said and "Warm, unhurried" in said and "you go" in said and "print" not in said and "**" not in said
    assert set(gateway.shares) == {"qwen-tts"} and gateway.chats[0]["leave_gb"] == gateway.noting[0]["leave_gb"] == 8
    base = f"/api/chats/{chat}/messages/{reply['id']}"
    assert client.get(f"{base}/audio").content.startswith(b"RIFF")
    (file,) = settings.outputs_dir.rglob("*.wav")
    assert file.with_suffix(".txt").read_text(encoding="utf-8") == "Here you go:\nDone."
    # Again, in another way
    again = client.post(f"{base}/speak", json={"manner": {"emotion": "anger", "delivery": "whisper"}}).json()
    assert again["mood"]["emotion"] == "anger" and "angry" in gateway.speech[1][1] and len(list(settings.outputs_dir.rglob("*.wav"))) == 1
    # Without it, the reply is faster. It can still be recorded later, the way it was meant.
    gateway.notes = [note(emotion="calm")]
    silent = client.say(chat, "Quietly", speak=False)
    assert not silent["audio"] and silent["mood"]["emotion"] == "calm" and gateway.shares[-1] is None and len(gateway.speech) == 2
    assert client.post(f"/api/chats/{chat}/messages/{silent['id']}/speak").json()["audio"] and "calm" in gateway.speech[2][1]
    client.delete(f"/api/chats/{chat}")
    assert not list(settings.outputs_dir.rglob("*"))


def test_a_voice_that_fails(client, gateway):
    ada = client.make(voice=VOICE)
    chat = client.chat(ada)
    gateway.down = {"qwen-tts"}
    reply = client.say(chat, "Hi")
    assert reply["status"] == "done" and not reply["audio"] and "not running" in reply["speech_error"]
    base = f"/api/chats/{chat}/messages/{reply['id']}"
    assert client.post(f"{base}/speak").status_code == 502 and client.get(f"{base}/audio").status_code == 404
    gateway.down = set()
    assert client.post(f"{base}/speak").json()["speech_error"] is None
    assert client.post(f"/api/chats/{chat}/messages/{client.messages(chat)[0]['id']}/speak").status_code == 409
    gateway.answers = ["```\nonly code\n```"]
    reply = client.say(chat, "Code")
    assert not reply["audio"] and reply["speech_error"] is None and reply["mood"] is None
    mute = client.chat(client.make())
    assert client.post(f"/api/chats/{mute}/messages/{client.say(mute, 'Hi')['id']}/speak").status_code == 409


def test_speaking_by_itself(client, gateway):
    ada = client.make(voice=VOICE)
    assert client.post(f"/api/assistants/{ada}/speak", json={"text": "The *bread* is ready.", "emotion": "joy"}).content.startswith(b"RIFF")
    assert "The bread is ready." in gateway.speech[0][1]
    assert client.post(f"/api/assistants/{ada}/speak", json={"text": "```x```"}).status_code == 409
    assert client.post("/api/speak", json={"voice": VOICE, "parts": [{"text": "Hi"}]}).content.startswith(b"RIFF")
    assert client.post("/api/transcribe", files={"audio": ("a.wav", b"RIFF")}, data={"assistant_id": ada}).json() == {"text": "Hello there."}


# ---------------------------------------------------------------------- attachments


def test_attachments(client, gateway):
    ada = client.make()
    chat = client.chat(ada)
    file = client.post("/api/files", files={"file": ("cat.png", b"1234", "image/png")}).json()
    reply = client.say(chat, "Who is this?", attachments=[file["id"]])
    assert reply["status"] == "done" and gateway.kept == {file["id"]} and client.messages(chat)[0]["attachments"][0]["name"] == "cat.png"
    stamp, picture, text = gateway.chats[0]["messages"][1]["content"]
    assert stamp["text"].startswith("(") and picture["image_url"]["url"] == f"file://{file['id']}" and text == {"type": "text", "text": "Who is this?"}
    got = client.get(f"/api/files/{file['id']}")
    assert got.content == b"1234" and got.headers["content-type"] == "image/png" and "x-secret" not in got.headers
    assert client.get(f"/api/files/{file['id']}", headers={"range": "bytes=1-2"}).status_code == 206
    # Only a picture, which names the chat
    other = client.chat(ada)
    client.say(other, "", attachments=[file["id"]])
    assert client.get(f"/api/chats/{other}").json()["title"] == "cat.png"
    client.delete(f"/api/chats/{chat}")
    assert file["id"] in gateway.files  # the other chat still has it
    gateway.down = {"qwen-chat"}
    client.delete(f"/api/chats/{other}")
    gateway.down = set()
    assert file["id"] in gateway.files
    client.delete(f"/api/chats/{client.chat(ada)}")  # the next chance
    end = time.time() + 5
    while gateway.files and time.time() < end:
        time.sleep(0.01)
    assert not gateway.files
    for missing in ("0" * 32, file["id"]):
        assert client.post(f"/api/chats/{client.chat(ada)}/messages", json={"text": "x", "attachments": [missing]}).status_code == 400
        assert client.get(f"/api/files/{missing}").status_code == 404
    assert client.post(f"/api/assistants/{ada}/messages", json={"text": "x", "attachments": ["../../v1/models"]}).status_code == 422
    r = client.post("/api/files", files={"file": ("a.zip", b"PK", "application/zip")})
    assert r.status_code == 415 and r.json() == {"detail": "This file has no text"}


def test_an_attachment_that_is_gone(client, gateway):
    chat = client.chat(client.make())
    file = client.post("/api/files", files={"file": ("cat.png", b"1234", "image/png")}).json()
    client.say(chat, "Look", attachments=[file["id"]])
    gateway.files.clear()
    assert client.say(chat, "And?")["status"] == "done" and '"cat.png" is no longer there' in gateway.chats[1]["messages"][1]["content"]


# ---------------------------------------------------------------------- long chats and restarts


def test_long_chats_are_summarized(client, gateway):
    gateway.context = 8000
    chat = client.chat(client.make(tools=False, remembers=False))
    for i in range(12):
        gateway.answers.append(f"Answer {i}. " + "word " * 400)
        reply = client.say(chat, f"Question {i}")
        assert reply["status"] == "done"
    assert gateway.summaries and "Question 0" in gateway.summaries[0]["messages"][1]["content"]
    messages = client.messages(chat)
    marked = [m for m in messages if m["summary"]]
    assert len(messages) == 24 and marked and all(m["role"] == "user" for m in marked)
    last = json.dumps(gateway.chats[-1])
    assert f"Summary {len(gateway.summaries)}" in system(gateway.chats[-1]) and "Question 0" not in last and "Question 10" in last and "Question 11" in last
    if len(gateway.summaries) > 1:  # each one goes on from the one before, and reads nothing twice
        assert "Summary 1" in gateway.summaries[1]["messages"][1]["content"] and "Question 0" not in gateway.summaries[1]["messages"][1]["content"]
    # A single message that is too long is still sent, and what came before it isn't lost.
    client.say(chat, "x " * 9000)
    assert "Question 11" in gateway.summaries[-1]["messages"][1]["content"]


def test_after_a_restart(client, gateway, settings):
    ada = client.make()
    chat = client.chat(ada)
    client.say(chat, "Remember me")
    client.app.state  # the first one is still open: the database can be read by both
    from poly_assistant.store import Store
    store = Store(settings.data_dir, settings.outputs_dir)
    store.add_message(chat, "assistant", "half a rep", status="running")
    store.close()
    with Client(create_app(settings, gateway)) as other:
        assert [m["status"] for m in other.messages(chat)] == ["done", "done", "stopped"]
