import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from code_studio.app import create_app
from code_studio.docker import Docker
from code_studio.instances import Instances, file_name
from code_studio.models import NewInstance


def create(world, **options):
    response = world.client.post("/api/instances", json={"name": "My Game"} | options)
    assert response.status_code == 201, response.text
    return response.json()


def container(world, instance):
    return world.docker.containers[f"ai-studio-code-{instance['id']}"]


def environment(world, instance):
    return dict(e.split("=", 1) for e in container(world, instance)["Env"])


def test_an_instance_from_start_to_end(world):
    made = create(world, git_name="Me")
    assert made["state"] == "running" and made["error"] is None and made["work"] == "my-game" and "token" not in json.dumps(made)
    c = container(world, made)
    assert c["Image"] == "ai-studio-code-agent" and c["WorkingDir"] == "/work/my-game"
    host = c["HostConfig"]
    assert {m["Target"]: m["Source"] for m in host["Mounts"]} == {
        "/home/agent": str(world.folder.resolve()) + "/homes/default", "/work/my-game": str(world.folder.resolve()) + "/work/my-game",
        "/attachments": f"{world.folder.resolve()}/attachments/{made['id']}"}
    assert host["CapDrop"] == ["ALL"] and host["NetworkMode"] == "ai-studio-agents" and host["Memory"] == 8 * 1024**3
    assert "docker.sock" not in json.dumps(c) and "Privileged" not in host
    (world.folder / "work" / "my-game" / "main.py").write_text("x")

    url = f"/api/instances/{made['id']}"
    assert world.client.post(f"{url}/stop").json()["state"] == "stopped" and not world.docker.containers
    assert world.client.get("/api/instances").json()[0]["state"] == "stopped"
    changed = world.client.patch(url, json={"name": "Game", "setup": {"cli": "shell", "provider": "own"}}).json()
    assert changed["name"] == "Game" and changed["setup"]["cli"] == "shell"
    assert world.client.post(f"{url}/start").json()["state"] == "running"
    assert environment(world, made)["AGENT_CLI"] == "shell"
    assert world.client.post(f"{url}/start").json()["state"] == "running" and len(world.docker.containers) == 1  # again
    assert world.client.delete(url).status_code == 204 and not world.docker.containers
    assert world.client.get(url).status_code == 404
    assert (world.folder / "work" / "my-game" / "main.py").exists()
    assert world.client.get("/api/options").json() == {"problem": None, "game_problem": None, "reverse_problem": None, "folders": {"homes": ["default"], "work": ["my-game"]}, "local_context": 65536}


def test_folders_are_new_unless_chosen(world):
    assert [create(world)["work"] for _ in range(2)] == ["my-game", "my-game-2"]
    assert create(world, work="my-game", home="other")["work"] == "my-game"
    assert create(world, name="日本")["work"] == "work"
    for bad in ({"work": "../x"}, {"work": "/etc"}, {"home": ".."}, {"home": "A"}, {"clone": "--upload-pack=x"}, {"clone": "ext::sh -c x"}, {"clone": "/etc"},
                {"name": " "}, {"provider": "openrouter"}, {"git_name": "a\nb"}, {"cli": "sh"}):
        assert world.client.post("/api/instances", json={"name": "x"} | bad).status_code == 422, bad
    for good in ("https://example.com/a/b.git", "git@example.com:a/b.git", "ssh://git@example.com/a"):
        assert environment(world, create(world, clone=good))["AGENT_CLONE"] == good


def test_claude_code_with_each_provider(world):
    env = environment(world, create(world, auto_approve=True, git_name="Me", git_email="me@example.com"))
    assert env["ANTHROPIC_BASE_URL"] == "http://code:8001" and env["ANTHROPIC_MODEL"] == env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] == "qwen"
    assert env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "65536" and env["AGENT_ARGS"] == "--dangerously-skip-permissions"
    assert env["GIT_COMMITTER_EMAIL"] == "me@example.com" and len(env["ANTHROPIC_AUTH_TOKEN"]) > 30
    env = environment(world, create(world, provider="own"))
    assert not [name for name in env if name.startswith("ANTHROPIC")] and env["AGENT_ARGS"] == ""
    env = environment(world, create(world, provider="anthropic"))
    assert "ANTHROPIC_MODEL" not in env and env["ANTHROPIC_BASE_URL"] == "http://code:8001"
    env = environment(world, create(world, provider="openrouter", model="a/b", context=200_000))
    assert env["ANTHROPIC_DEFAULT_OPUS_MODEL"] == "a/b" and env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] == "200000"


def test_opencode_with_each_provider(world):
    def config(**options):
        env = environment(world, create(world, cli="opencode", **options))
        return env, json.loads(env["OPENCODE_CONFIG_CONTENT"])

    env, c = config(auto_approve=True)
    provider = c["provider"]["ai-studio"]
    assert c["model"] == "ai-studio/qwen" and provider["npm"] == "@ai-sdk/openai-compatible" and provider["models"]["qwen"]["limit"]["context"] == 65536
    assert provider["options"] == {"baseURL": "http://code:8001/v1", "apiKey": "{env:AI_STUDIO_TOKEN}"} and env["AI_STUDIO_TOKEN"] and env["AGENT_ARGS"] == "--auto"
    _, c = config(model="https://huggingface.co/owner/name/blob/main/other-Q4_K_M.gguf")
    assert c["model"] == "ai-studio/qwen" and c["provider"]["ai-studio"]["models"]["qwen"]["name"] == "other-Q4_K_M"
    _, c = config(provider="anthropic")
    assert c["provider"]["ai-studio"]["npm"] == "@ai-sdk/anthropic" and c["model"].startswith("ai-studio/claude-")
    _, c = config(provider="openrouter", model="a/b")
    assert c["model"] == "ai-studio/a/b" and list(c["provider"]["ai-studio"]["models"]) == ["a/b"]
    env, c = config(provider="own")
    assert "provider" not in c and "AI_STUDIO_TOKEN" not in env


def test_an_agent_for_a_game(world):
    for folder in ("project", "history.git"):
        (world.folder / "games" / "my-game" / folder).mkdir(parents=True)
    made = create(world, game="my-game", provider="own", prompt="Make a game")
    assert made["state"] == "running" and made["game"] == made["work"] == "my-game" and create(world)["game"] is None
    c, here = container(world, made), str(world.folder.resolve())
    assert c["Image"] == "ai-studio-godot-agent" and c["WorkingDir"] == "/work/games/my-game"
    mounts = {m["Target"]: (m["Source"], m.get("ReadOnly", False)) for m in c["HostConfig"]["Mounts"]}
    assert mounts == {"/home/agent": (f"{here}/homes/default", False), "/work/games/my-game": (f"{here}/games/my-game/project", False),
                      "/attachments": (f"{here}/attachments/{made['id']}", True),
                      "/work/games/history.git": (f"{here}/games/my-game/history.git", True)}  # so that no agent can change how Git works for the service
    env = environment(world, made)
    assert env["AGENT_PROMPT"] == "Make a game" and env["AI_STUDIO_URL"] == "http://code:8001" and env["AI_STUDIO_TOKEN"]
    assert not (world.folder / "work" / "my-game").exists()

    gone = create(world, game="gone")
    assert gone["state"] == "stopped" and "games/gone" in gone["error"]
    for bad in ({"game": "../x"}, {"game": "a.b"}, {"game": "x", "work": "y"}, {"game": "x", "clone": "https://example.com/a.git"}):
        assert world.client.post("/api/instances", json={"name": "x"} | bad).status_code == 422, bad


def reverse(world, **options):
    (world.folder / "reverse" / "app" / "work").mkdir(parents=True, exist_ok=True)
    return create(world, reverse="app", home="reverse", **options)


def test_an_agent_for_reverse_engineering(world):
    made = reverse(world, offline=True, prompt="What is it?")
    assert made["state"] == "running" and made["reverse"] == made["work"] == "app" and made["game"] is None and made["setup"]["offline"]
    c, here = container(world, made), str(world.folder.resolve())
    assert c["Image"] == "ai-studio-reverse-agent" and c["WorkingDir"] == "/work/reverse/app" and c["HostConfig"]["NetworkMode"] == "ai-studio-agents-offline"
    assert {m["Target"]: (m["Source"], m.get("ReadOnly", False)) for m in c["HostConfig"]["Mounts"]} == {
        "/home/agent": (f"{here}/homes/reverse", False), "/work/reverse/app": (f"{here}/reverse/app/work", False), "/targets": (f"{here}/reverse/app/targets", True),
        "/analysis": (f"{here}/reverse/app/analysis", False), "/attachments": (f"{here}/attachments/{made['id']}", True)}
    env = environment(world, made)
    assert env["GHIDRA_HEADLESS_MAXMEM"] == "2G" and env["REA_GHIDRA_STARTUP_TIMEOUT_MS"] == "1800000" and int(env["CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT"]) > 1_800_000
    assert env["REA_GHIDRA_CHECKPOINT_DIR"] == "/analysis/ghidra" and env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert int(env["MAX_MCP_OUTPUT_TOKENS"]) == 65536 // 6 and "AI_STUDIO_URL" not in env
    assert not (world.folder / "work" / "app").exists()

    usual = environment(world, create(world))
    assert not [name for name in usual if "REA" in name or "GHIDRA" in name or "MCP" in name]
    (world.folder / "reverse" / "app" / "work").rmdir()
    assert "reverse/app" in world.client.post(f"/api/instances/{made['id']}/start").json()["detail"]
    for bad in ({"reverse": "../x"}, {"reverse": "x", "game": "y"}, {"reverse": "x", "work": "y"}, {"provider": "own", "offline": True}):
        assert world.client.post("/api/instances", json={"name": "x"} | bad).status_code == 422, bad


def test_which_tools_for_reverse_engineering(world):
    """The descriptions of all of them would fill up a small model that doesn't look them up one by one."""
    families = lambda **options: environment(world, reverse(world, **options))["REA_MCP_TOOL_FAMILIES"].split(",")  # noqa: E731
    few = ["session", "direct", "enhanced", "managed"]
    assert families(cli="opencode") == families(provider="openrouter", model="a/b") == few
    assert set(few) < set(families()) == set(families(provider="anthropic"))
    assert environment(world, reverse(world))["ENABLE_TOOL_SEARCH"] == "true"
    assert "MAX_MCP_OUTPUT_TOKENS" not in environment(world, reverse(world, provider="anthropic"))
    env = environment(world, reverse(world, cli="opencode", offline=True))
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    assert env["OPENCODE_DISABLE_MODELS_FETCH"] == "1" and config["mcp"]["rea"]["command"] == ["rea", "mcp"] and config["mcp"]["rea"]["timeout"] > 1_800_000
    assert config["permission"] == {"external_directory": {"/attachments/**": "allow", "/targets/**": "allow", "/analysis/**": "allow"}, "rea_capture_process_scenario": "deny"}


def test_what_an_agent_can_ask_about_its_game(world):
    (world.folder / "games" / "my-game" / "project").mkdir(parents=True)
    tokens = {p: world.instances.get(create(world, provider=p, game="my-game")["id"])["token"] for p in ("own", "local")}
    for token in tokens.values():
        world.relay.post("/studio/models", json={"name": "Tree"}, headers={"authorization": f"Bearer {token}"})
        request, body = world.asked[-1]
        assert str(request.url) == "http://gateway:8090/api/godot/games/my-game/models" and json.loads(body) == {"name": "Tree"} and token not in str(request.headers)
    assert world.relay.get("/studio/sprites", headers={"authorization": f"Bearer {tokens['own']}"}).status_code == 200
    assert str(world.asked[-1][0].url) == "http://gateway:8090/api/godot/games/my-game/sprites"
    count = len(world.asked)
    own, other = {"x-api-key": tokens["local"]}, {"x-api-key": world.instances.get(create(world)["id"])["token"]}
    for method, path in (("POST", "/studio/link"), ("GET", "/studio/models/../../other/models"), ("DELETE", "/studio/models"), ("GET", "/studio/sprites/knight/pictures/1"), ("GET", "/api/godot/games")):
        assert world.relay.request(method, path, headers=own).status_code in (404, 405), path
    assert world.relay.get("/studio/models", headers=other).status_code == 404  # it has no game
    assert world.relay.post("/v1/messages", json={}, headers={"x-api-key": tokens["own"]}).status_code == 401
    assert len(world.asked) == count


def test_what_docker_refuses(world):
    world.docker.image = False
    assert "docker compose build code-agent" in world.client.get("/api/options").json()["problem"]
    made = create(world)
    assert made["state"] == "stopped" and "docker compose build code-agent" in made["error"]
    assert world.client.post(f"/api/instances/{made['id']}/start").status_code == 503
    world.docker.image, world.docker.refuse_start = True, True
    response = world.client.post(f"/api/instances/{made['id']}/start")
    assert response.status_code == 502 and "no space left" in response.json()["detail"] and not world.docker.containers


def test_instances_are_remembered(world):
    made = create(world)
    again = Instances(world.settings, Docker(world.settings.docker_host))
    assert again.get(made["id"])["work"] == "my-game"


def test_reading_and_typing(world):
    url = f"/api/instances/{create(world)['id']}"
    assert world.client.get(f"{url}/output?lines=10").json() == {"text": "hello\nworld"}
    assert world.client.post(f"{url}/input", json={"text": "-fix the bug; $(x)"}).status_code == 204
    assert world.client.post(f"{url}/input", json={"key": "Escape"}).status_code == 204
    commands = [c[2:] for c in world.docker.execs.values()]
    assert commands == [["capture-pane", "-p", "-t", "main", "-S", "-10"], ["send-keys", "-t", "main", "-l", "--", "-fix the bug; $(x)"],
                        ["send-keys", "-t", "main", "Enter"], ["send-keys", "-t", "main", "Escape"]]
    assert world.client.post(f"{url}/input", json={"key": "rm"}).status_code == 422
    world.client.post(f"{url}/stop")
    assert world.client.get(f"{url}/output").status_code == 409


def test_attaching_files(world):
    made = create(world)
    url = f"/api/instances/{made['id']}"
    files = [("files", ("../My sketch (1).png", b"png")), ("files", ("notes.md", b"one")), ("files", ("notes.md", b"two"))]
    given = world.client.post(f"{url}/attachments", files=files)
    assert given.status_code == 201, given.text
    names = {f["name"] for f in given.json()}
    assert names == {"My-sketch-(1).png", "notes.md", "notes-2.md"} and (world.folder / "attachments" / made["id"] / "notes-2.md").read_bytes() == b"two"
    assert world.client.post(f"{url}/input", json={"text": "Do it like this", "attachments": ["My-sketch-(1).png", "notes.md"]}).status_code == 204
    typed = [c[-1] for c in world.docker.execs.values() if "-l" in c]
    assert typed == ["Do it like this\n\nAttached files:\n- /attachments/My-sketch-(1).png\n- /attachments/notes.md"]

    assert world.client.delete(f"{url}/attachments/notes.md").status_code == 204
    assert {f["name"] for f in world.client.get(f"{url}/attachments").json()} == names - {"notes.md"}
    for name in ("notes.md", "..", ".part"):
        assert world.client.post(f"{url}/input", json={"attachments": [name]}).status_code == 404, name
    world.docker.old = True  # an instance from before there were attachments
    refused = world.client.post(f"{url}/attachments", files=files)
    assert refused.status_code == 409 and "Start it again" in refused.json()["detail"]
    world.client.delete(url)
    assert not (world.folder / "attachments" / made["id"]).exists()


def test_files_for_the_beginning(world):
    made = create(world, start=False, prompt="Make a game", cli="opencode")
    url = f"/api/instances/{made['id']}"
    assert made["state"] == "stopped" and world.client.post(f"{url}/attachments", files=[("files", ("idea.txt", b"frogs"))]).status_code == 201
    world.client.post(f"{url}/start")
    env = environment(world, made)
    assert env["AGENT_PROMPT"] == "Make a game\n\nAttached files:\n- /attachments/idea.txt"
    assert json.loads(env["OPENCODE_CONFIG_CONTENT"])["permission"] == {"external_directory": {"/attachments/**": "allow"}}


def test_files_for_a_shell(world):
    url = f"/api/instances/{create(world, cli='shell', provider='own')['id']}"
    world.client.post(f"{url}/attachments", files=[("files", ("a (1).txt", b"x"))])
    world.client.post(f"{url}/input", json={"text": "cat", "enter": False, "attachments": ["a-(1).txt"]})
    assert [c[-1] for c in world.docker.execs.values() if "-l" in c] == ["cat '/attachments/a-(1).txt'"]


def test_the_names_of_attached_files():
    names = {"C:\\x\\a b.txt": "a-b.txt", ".env": "env", "-rf": "rf", "Größe.pdf": "Größe.pdf", "a;$(x).sh": "a-(x).sh", "": "file", "///": "file", "x" * 200 + ".png": "x" * 80 + ".png"}
    assert {given: file_name(given) for given in names} == names


def test_a_terminal(world):
    url = f"/api/instances/{create(world)['id']}"
    with world.client.websocket_connect(f"{url}/terminal?cols=100&rows=30") as ws:
        assert ws.receive_bytes() == b"welcome"
        ws.send_bytes("é\x1b[A".encode())
        assert ws.receive_bytes() == "é\x1b[A".encode()
        for size in ('{"cols": 90, "rows": 20}', "nonsense", '{"cols": 99999, "rows": 0}'):
            ws.send_text(size)
        ws.send_bytes(b"x")
        assert ws.receive_bytes() == b"x"
    assert world.docker.left.wait(3)
    assert world.docker.sizes == [(100, 30), (90, 20), (500, 2)]

    world.docker.typed.clear()
    with world.client.websocket_connect(f"{url}/terminal") as ws:
        ws.receive_bytes()
        ws.send_bytes(b"exit")
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_bytes()
        assert e.value.code == 4410
    world.client.post(f"{url}/stop")
    for path, code in ((url, 4409), ("/api/instances/nothing", 4404)):
        with world.client.websocket_connect(f"{path}/terminal") as ws, pytest.raises(WebSocketDisconnect) as e:
            ws.receive_bytes()
        assert e.value.code == code


def test_agents_cannot_use_the_api(world):
    made = create(world)
    app = create_app(world.settings, world.instances)
    for address in ("172.30.0.7", "172.31.0.7", "fd00:1::5", "::ffff:172.30.0.7", "unknown"):
        agent = TestClient(app, client=(address, 1234))
        assert agent.get("/api/instances").status_code == 403, address
        assert agent.post(f"/api/instances/{made['id']}/input", json={"text": "x"}).status_code == 403
        with pytest.raises(WebSocketDisconnect), agent.websocket_connect(f"/api/instances/{made['id']}/terminal"):
            pass
    # Its own health check, and the gateway. (Not by asking for the instances: a Docker client belongs to one event loop.)
    assert [asyncio.run(world.instances.is_agent(a)) for a in ("127.0.0.1", "::1", "172.18.0.2")] == [False] * 3


def test_nobody_gets_in_when_the_agents_network_is_unknown(world):
    lost = Instances(world.settings, Docker("tcp://127.0.0.1:9"))
    client = TestClient(create_app(world.settings, lost), client=("172.18.0.2", 1))
    response = client.get("/api/instances")
    assert response.status_code == 503 and "Docker can't be reached" in response.json()["detail"]
    assert client.get("/api/health").status_code == 200


def test_the_way_to_the_models(world):
    tokens = {p: world.instances.get(create(world, provider=p, model="a/b")["id"])["token"] for p in ("own", "local", "anthropic", "openrouter")}
    for provider, path in (("local", "/v1/messages"), ("anthropic", "/providers/anthropic/v1/messages"), ("openrouter", "/providers/openrouter/v1/messages")):
        for headers in ({"x-api-key": tokens[provider]}, {"authorization": f"Bearer {tokens[provider]}"}):
            response = world.relay.post("/v1/messages?beta=true", json={"model": "m"}, headers=headers | {"anthropic-beta": "b"})
            assert response.text == "data: hi\n\n"
            request, body = world.asked[-1]
            assert str(request.url) == f"http://gateway:8090{path}?beta=true" and request.headers["anthropic-beta"] == "b"
            assert json.loads(body) == {"model": "m"} | ({"use_model": "a/b"} if provider == "local" else {})
            assert tokens[provider] not in str(request.headers)
    usual = world.instances.get(create(world)["id"])["token"]
    for token, sent in ((usual, b'{"model": "m"}'), (tokens["local"], b"not JSON"), (tokens["local"], b"[1]")):  # as they are
        world.relay.post("/v1/messages", content=sent, headers={"x-api-key": token})
        assert world.asked[-1][1] == sent
    count = len(world.asked)
    for token in ("", "x", tokens["own"]):
        assert world.relay.post("/v1/messages", json={}, headers={"x-api-key": token}).status_code == 401
    for method, path in (("GET", "/api/code/instances"), ("GET", "/lease/wan"), ("POST", "/v1/files"), ("GET", "/v1/models/..%2f..%2fapi/status")):
        assert world.relay.request(method, path, headers={"x-api-key": tokens["local"]}).status_code == 404, path
    assert len(world.asked) == count


def test_the_names_of_new_folders():
    assert NewInstance(name=" A ").name == "A"
