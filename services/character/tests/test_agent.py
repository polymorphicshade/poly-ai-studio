"""Characters that use the tools of Qwen Chat."""

import json

from conftest import SEARCH, answer, use

from poly_character import mind
from poly_character.models import ToolUse

VOICE = {"engine": "qwen-tts", "id": "ryan", "description": "Dry"}


def reply(chat):
    assert chat["error"] is None
    return chat["messages"][-1]


def test_only_agents_have_tools(client, gateway):
    chat = client.make()
    assert client.get(f"/api/characters/{client.owner(chat)}").json()["agent"] is False
    client.say(chat, "What's the weather?")
    assert "tools" not in gateway.chats[0] and "tools" not in gateway.chats[0]["messages"][0]["content"] and gateway.chats[0]["response_format"]


def test_an_agent_looks_things_up(client, gateway):
    chat = client.make(agent=True)
    gateway.results = {"web_search": "1. Weather\nhttps://w.example/\nRain", "calculate": "42"}
    gateway.answers = [[use("web_search", query="weather"), use("calculate", expression="6*7")], [use("fly")], answer("Rain. Of course.", "sarcasm")]
    said = reply(client.say(chat, "What's the weather?"))
    assert said["text"] == "Rain. Of course." and said["parts"][0]["emotion"] == "sarcasm"
    assert [(t["name"], t["error"]) for t in said["tools"]] == [("web_search", False), ("calculate", False), ("fly", True)] and "Rain" in said["tools"][0]["result"]
    assert sorted(gateway.used) == [("calculate", '{"expression": "6*7"}'), ("fly", "{}"), ("web_search", '{"query": "weather"}')]

    first, second, third = gateway.chats  # the last one was right without being held to the schema
    assert "What Mara can do" in first["messages"][0]["content"] and first["tools"] == gateway.tools
    asked, *found = second["messages"][-3:]
    assert [c["function"]["name"] for c in asked["tool_calls"]] == ["web_search", "calculate"] and [f["content"] for f in found] == [
        "1. Weather\nhttps://w.example/\nRain", "42"]
    assert [c["id"] for c in asked["tool_calls"]] == [f["tool_call_id"] for f in found]
    ids = [c["id"] for m in third["messages"] for c in m.get("tool_calls", [])]
    assert len(set(ids)) == 3

    # Later it still knows what it looked up, unless it is no agent any more.
    client.say(chat, "And tomorrow?")
    assert [m["role"] for m in gateway.chats[-1]["messages"]] == ["system", "user", "assistant", "tool", "tool", "tool", "assistant", "user"]
    client.put(f"/api/characters/{client.owner(chat)}", json={"name": "Mara"})
    client.say(chat, "Hm")
    assert "tool" not in {m["role"] for m in gateway.chats[-1]["messages"]} and "tools" not in gateway.chats[-1]


def test_an_answer_in_the_wrong_form_is_asked_for_again(client, gateway):
    chat = client.make(agent=True)
    for wrong in ("It rains.", '{"parts": [{"text": "It rains."}]}', "```json\n{", ""):
        gateway.answers = [wrong, answer("Rain.", "sadness")]
        assert reply(client.say(chat, "Weather?"))["parts"][0]["emotion"] == "sadness"
        assert gateway.chats[-1]["tool_choice"] == "none" and gateway.chats[-1]["response_format"] and gateway.chats[-1]["tools"]
    count = len(gateway.chats)
    gateway.answers = ["```json\n" + answer("Fine") + "\n```"]
    assert reply(client.say(chat, "Hi"))["text"] == "Fine" and len(gateway.chats) == count + 1


def test_a_mood_that_there_is_not_is_asked_for_again(client, gateway):
    chat = client.make(agent=True)
    gateway.answers = [answer("Great!", "happy"), answer("Great!", "joy")]
    assert reply(client.say(chat, "I won"))["parts"][0]["emotion"] == "joy"
    assert "response_format" not in gateway.chats[0] and gateway.chats[1]["response_format"]


def test_it_comes_to_an_end(client, gateway):
    chat = client.make(agent=True)
    gateway.answers = [[use("web_search", query="more")]] * mind.MAX_ROUNDS + [answer("Enough.")]
    said = reply(client.say(chat, "Search"))
    assert said["text"] == "Enough." and len(said["tools"]) == mind.MAX_ROUNDS and gateway.chats[-1]["tool_choice"] == "none"


def test_whatever_tools_there_are(client, gateway):
    chat = client.make(agent=True)
    gateway.tools = [SEARCH, {"type": "function", "function": {"name": "new/tool", "description": "Added later", "parameters": {}}}]
    gateway.results = {"new%2Ftool": "It works", "tool": "It works"}
    gateway.answers = [[use("new/tool")], answer("Ha")]
    assert reply(client.say(chat, "Hi"))["tools"][0]["name"] == "new/tool"
    gateway.tools = []
    client.say(chat, "Hi")
    assert "tools" not in gateway.chats[-1] and gateway.chats[-1]["response_format"]


def test_what_it_is_doing_and_stopping_it(client, gateway):
    chat = client.make(agent=True)
    gateway.answers = [[use("web_search", query="tea")]]
    gateway.slow_tools = True
    client.post(f"/api/chats/{chat}/messages", json={"text": "Tea?"})
    while not (now := client.get(f"/api/chats/{chat}/messages").json())["using"]:
        assert now["state"] == "thinking"
    assert now["using"] == {"name": "web_search", "arguments": '{"query": "tea"}'}
    now = client.post(f"/api/chats/{chat}/stop").json()
    assert now["state"] == "idle" and now["using"] is None and now["total"] == 1


def test_a_speaking_agent_leaves_the_same_room_all_the_way(client, gateway):
    """The chat model would load again for another amount."""
    chat = client.make(agent=True, voice=VOICE)
    gateway.answers = [[use("web_search", query="x")], "no JSON", answer("Hi")]
    assert reply(client.say(chat, "Hi"))["audio"]
    assert [c["leave_gb"] for c in gateway.chats] == [8, 8, 8] and gateway.gpu == [("qwen-chat", "qwen-tts")] * 3 + [("qwen-tts", "qwen-tts")]


def test_long_results_make_room(client, gateway):
    chat = client.make(agent=True)
    gateway.context = 12_000
    gateway.results = {"web_search": "word " * 4000}  # about 6700 tokens
    gateway.answers = [[use("web_search", query="1")], [use("web_search", query="2"), use("web_search", query="3")], answer("Phew")]
    said = reply(client.say(chat, "Hi"))
    assert all(len(t["result"]) == mind.KEPT_RESULT + 1 for t in said["tools"])
    for sent in gateway.chats:
        assert mind.tokens(json.dumps([sent["messages"], sent["tools"]])) + mind.MAX_TOKENS < 12_300
    old, *new = [m["content"] for m in gateway.chats[-1]["messages"] if m["role"] == "tool"]
    assert old == mind.TRIMMED and all(len(n) > 1000 for n in new)


def test_arguments_the_model_wrote_wrong_are_not_sent_back():
    calls = [ToolUse(name="x", arguments=a) for a in ('{"a": 1', "[]", "", '{"a": 1}')]
    assert [c["function"]["arguments"] for c in mind.tool_turns(calls, "c")[0]["tool_calls"]] == ["{}", "{}", "{}", '{"a": 1}']


def test_tools_count_when_a_conversation_gets_long():
    mara = {"id": "mara", "agent": True}
    message = {"id": 1, "role": "character", "character_id": "mara", "name": "Mara", "action": "", "context": None, "text": "Hm.", "created": 0, "parts": [], "thought": "",
               "tools": [ToolUse(name="web_search", arguments="{}", result="x" * 2000).model_dump()]}
    many = [message | {"id": i} for i in range(60)]
    assert mind.to_summarize(many, mara, 20_000) and not mind.to_summarize(many, mara | {"agent": False}, 20_000)
