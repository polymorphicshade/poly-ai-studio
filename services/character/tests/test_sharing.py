"""The chat and the speech model side by side on the GPU."""

import pytest
from conftest import Client

from poly_character.app import create_app

VOICE = {"engine": "qwen-tts", "id": "ryan", "description": "Dry"}
TOGETHER = [("qwen-chat", "qwen-tts"), ("qwen-tts", "qwen-tts")]
ALONE = [("qwen-chat", None), ("qwen-tts", None)]


def turn(client, gateway, character, **more):
    gateway.gpu.clear()
    chat = client.say(character, "Hi", **more)
    assert chat["error"] is None and [m["role"] for m in chat["messages"]] == ["user", "character"]
    assert chat["messages"][1]["speech_error"] is None
    return list(gateway.gpu)


def test_a_spoken_reply_keeps_both_loaded(client, gateway):
    mara = client.make(voice=VOICE)
    assert turn(client, gateway, mara) == turn(client, gateway, mara) == TOGETHER
    assert gateway.chats[-1]["leave_gb"] == 8
    assert turn(client, gateway, client.make(voice={"engine": "chatterbox", "id": "default"})) == [("qwen-chat", "chatterbox"), ("chatterbox", "chatterbox")]


def test_only_when_there_is_something_to_say(client, gateway):
    assert turn(client, gateway, client.make(voice=VOICE), speak=False) == [("qwen-chat", None)]
    assert turn(client, gateway, client.make()) == [("qwen-chat", None)]
    assert all("leave_gb" not in c for c in gateway.chats)


def test_someone_without_a_voice_among_others(client, gateway):
    mara, teo = (client.owner(client.make(**more)) for more in ({"voice": VOICE}, {"name": "Teo"}))
    chat = client.post(f"/api/characters/{mara}/chats", json={"characters": [mara, teo]}).json()["id"]
    client.say(chat, "Hi", everyone=True)
    # The model doesn't load again to give Teo the whole GPU.
    assert gateway.gpu == [*TOGETHER, ("qwen-chat", "qwen-tts")] and [c["leave_gb"] for c in gateway.chats] == [8, 8]


def test_the_microphone_and_trying_a_voice(client, gateway):
    assert client.post("/api/transcribe", files={"audio": ("a.wav", b"x")}).json()["text"] == "Hello there."
    assert client.post("/api/speak", json={"voice": VOICE, "parts": [{"text": "Hi"}]}).status_code == 200
    assert gateway.gpu == [("qwen-tts", "qwen-tts")] * 2


def test_other_voices_in_the_way(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.full = lambda service, share: service == "qwen-tts" and ("qwen-tts", "unload") not in gateway.gpu
    assert turn(client, gateway, mara) == [*TOGETHER, ("qwen-tts", "unload"), ("qwen-tts", "qwen-tts")]
    gateway.full = lambda *_: False
    turn(client, gateway, mara)
    assert gateway.chats[-1]["leave_gb"] == 8  # there was room enough


def test_more_room_when_it_is_not_enough(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.full = lambda service, share: service == "qwen-tts" and share
    for gb in (8, 12, 16):
        assert turn(client, gateway, mara) == [*TOGETHER, ("qwen-tts", "unload"), ("qwen-tts", "qwen-tts"), ("qwen-tts", None)]
        assert gateway.chats[-1]["leave_gb"] == gb
    assert turn(client, gateway, mara) == ALONE  # then they take turns


def test_a_chat_model_that_needs_the_whole_gpu(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.full = lambda service, share: service == "qwen-chat" and share
    assert turn(client, gateway, mara) == [("qwen-chat", "qwen-tts"), *ALONE]
    assert turn(client, gateway, mara) == ALONE


def test_errors_that_sharing_has_nothing_to_do_with(client, gateway):
    mara = client.make(voice=VOICE)
    gateway.full = lambda service, share: True  # alone, too
    assert "out of memory" in client.say(mara, "Hi")["error"]
    gateway.full = lambda service, share: service == "qwen-tts"
    assert "out of memory" in client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()["messages"][-1]["speech_error"]
    gateway.full = lambda *_: False
    assert client.post(f"/api/chats/{mara}/reply", json={"wait": True}).json()["error"] is None
    assert gateway.chats[-1]["leave_gb"] == 8


def test_taking_turns(gateway, settings):
    settings.speech_gb = 0
    with Client(create_app(settings, gateway)) as client:
        assert turn(client, gateway, client.make(voice=VOICE)) == ALONE


@pytest.mark.parametrize("text,gb", [("", 8), ("12.5", 12.5), ("0", 0)])
def test_the_setting(text, gb):
    from poly_character.config import Settings

    assert Settings.from_env({"CHARACTER_SPEECH_GB": text}).speech_gb == gb
