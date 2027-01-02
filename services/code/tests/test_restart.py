import asyncio
import json
import socket

from code_studio.restart import Restart


def one(service, name=None, **labels):
    return {"Id": name or service, "State": "running", "Labels": {"com.docker.compose.project": "studio", "com.docker.compose.service": service, "com.docker.compose.oneoff": "False"} | labels}


def studio(world):
    """This container, and the others of the project."""
    host = socket.gethostname()
    world.docker.containers[host] = {"state": "running", "Labels": {}}
    original = world.docker.answer

    def answer(method, path, query, body):
        if path == f"/containers/{host}/json":
            return 200, {"Id": "me", "Config": {"Labels": {"com.docker.compose.project": "studio"}}}
        return original(method, path, query, body)

    world.docker.answer = answer
    world.docker.project = [one("gateway"), one("code", "me"), one("qwen-chat"), one("blender", "stuck"), one("init", "once", **{"com.docker.compose.oneoff": "True"})]


def restarted(world):
    return [path.split("/")[2] for _, path, _ in world.docker.calls if path.endswith("/restart")]


def test_the_gateway_comes_last_and_then_this_one(world):
    studio(world)
    ended = []

    async def run():
        restart = Restart(world.instances.docker, end=lambda: ended.append(restarted(world)), pause=0)
        names = await restart.begin()
        await restart.task
        return names

    assert asyncio.run(run()) == ["blender", "gateway", "qwen-chat", "code"]
    assert ended == [restarted(world)] and sorted(ended[0][:2]) == ["qwen-chat", "stuck"] and ended[0][2:] == ["gateway"]  # one that fails doesn't stop the others


def test_without_compose(world):
    r = world.client.post("/api/restart")
    assert r.is_error and "Docker Compose" in json.dumps(r.json()) and not restarted(world)
