"""Other providers' models: the key stays in the gateway."""

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.app import create_app, create_inner_app
from gateway.providers import Providers


@pytest.fixture()
def setup(make_world, tmp_path):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.url.path.endswith("/models"):
            if request.headers.get("x-api-key") == "bad":
                return httpx.Response(401, json={"error": {"message": "invalid x-api-key"}})
            return httpx.Response(200, json={"data": [{"id": "b/two", "name": "Two", "context_length": 5}, {"id": "a/one", "display_name": "One", "max_input_tokens": 9}]})
        return httpx.Response(200, stream=httpx.ByteStream(b"data: x\n\n"), headers={"content-type": "text/event-stream", "set-cookie": "a=b", "request-id": "r1"})

    world = make_world(settings_file=tmp_path / "settings.json")
    providers = Providers(world.preferences, httpx.MockTransport(answer))
    with TestClient(create_app(world.hub, preferences=world.preferences, providers=providers)) as outer, \
            TestClient(create_inner_app(world.hub, world.preferences, providers)) as inner:
        yield world, outer, inner, asked


def test_keys_are_added_on_the_way_and_never_shown(setup):
    world, outer, inner, asked = setup
    assert inner.post("/providers/anthropic/v1/messages", json={}).status_code == 401 and not asked
    r = outer.patch("/api/settings", json={"keys": {"anthropic": " sk-ant-1 ", "openrouter": "sk-or-1"}})
    assert r.json()["keys"] == {"anthropic": True, "openrouter": True}
    assert not any("sk-" in outer.get(path).text for path in ("/api/settings", "/api/providers", "/openapi.json"))

    headers = {"x-api-key": "from-the-container", "authorization": "Bearer x", "anthropic-version": "2023-06-01", "anthropic-beta": "b", "cookie": "c=d"}
    r = inner.post("/providers/anthropic/v1/messages?beta=true", json={"model": "m"}, headers=headers)
    assert r.text == "data: x\n\n" and r.headers["request-id"] == "r1" and "set-cookie" not in r.headers
    sent = asked[-1]
    assert str(sent.url) == "https://api.anthropic.com/v1/messages?beta=true" and sent.read() == b'{"model":"m"}'
    assert sent.headers["x-api-key"] == "sk-ant-1" and sent.headers["anthropic-beta"] == "b"
    assert "authorization" not in sent.headers and "cookie" not in sent.headers

    inner.post("/providers/openrouter/v1/chat/completions", json={}, headers=headers)
    assert str(asked[-1].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert asked[-1].headers["authorization"] == "Bearer sk-or-1" and "x-api-key" not in asked[-1].headers

    # Taking one away leaves the other, and the password.
    assert outer.patch("/api/settings", json={"keys": {"anthropic": ""}}).json()["keys"] == {"anthropic": False, "openrouter": True}
    assert inner.post("/providers/anthropic/v1/messages", json={}).status_code == 401


def test_only_requests_to_models_get_the_key(setup):
    world, outer, inner, asked = setup
    world.preferences.change(keys={"anthropic": "sk-ant-1"})
    for method, path in (("GET", "v1/files"), ("POST", "v1/files"), ("GET", "v1/organizations/users"), ("POST", "v1/messages/batches"),
                         ("GET", "v1/messages"), ("GET", "v1/models/%2e%2e/files"), ("POST", "v1/messages/../files")):
        assert inner.request(method, f"/providers/anthropic/{path}").status_code in (403, 404), path
    assert inner.get("/providers/other/v1/models").status_code == 404
    assert not asked
    assert outer.post("/providers/anthropic/v1/messages", json={}).status_code in (404, 405)  # only for the services
    for key in ("a b", "ä", "x" * 501):
        assert outer.patch("/api/settings", json={"keys": {"anthropic": key}}).status_code == 422
    assert outer.patch("/api/settings", json={"keys": {"other": "x"}}).status_code == 422


def test_the_models_to_choose_from(setup):
    world, outer, _, asked = setup
    assert [p["ready"] for p in outer.get("/api/providers").json()["providers"]] == [False, False]
    assert outer.get("/api/providers/openrouter/models").status_code == 401
    world.preferences.change(keys={"openrouter": "k", "anthropic": "bad"})
    for _ in range(2):
        assert outer.get("/api/providers/openrouter/models").json()["models"] == [
            {"id": "a/one", "name": "One", "context": 9}, {"id": "b/two", "name": "Two", "context": 5}]
    assert len(asked) == 1  # remembered
    r = outer.get("/api/providers/anthropic/models")
    assert r.status_code == 502 and "invalid x-api-key" in r.json()["detail"]
