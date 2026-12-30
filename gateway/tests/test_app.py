import httpx
import pytest
from fastapi.testclient import TestClient
from live import eventually, serve

from gateway.app import create_embed_app


def rows(response):
    return {row["id"]: row for row in response.json()["services"]}


def test_status(world, client):
    world.fakes["chatterbox"].loaded = ["turbo", "vc"]
    world.fakes["stable-diffusion"].loaded = ["sd15"]
    world.fakes["qwen-tts"].status = 500
    world.stop("qwen-image")
    r = client.get("/api/status")
    got = rows(r)
    assert r.json()["gpus"][0]["total_gb"] == 24.0
    assert got["chatterbox"]["state"] == "online" and got["chatterbox"]["loaded"] == ["turbo", "vc"]
    assert got["stable-diffusion"]["loaded"] is None and got["stable-diffusion"]["vram_gb"] == 2.0
    assert got["framepack"]["loaded"] == [] and got["framepack"]["vram_gb"] == 3.5
    assert got["qwen-image"]["state"] == "offline"
    assert got["qwen-tts"]["state"] == "error" and "500" in got["qwen-tts"]["error"]


def test_unload_one(world, client):
    world.fakes["chatterbox"].loaded = ["turbo"]
    r = client.post("/api/services/chatterbox/unload")
    assert r.json()["unloaded"] == ["turbo"] and r.json()["vram"]["free_gb"] == 20.0
    world.fakes["chatterbox"].busy = True
    r = client.post("/api/services/chatterbox/unload")
    assert r.status_code == 409 and r.json()["detail"] == "A request is running"
    world.stop("framepack")
    assert client.post("/api/services/framepack/unload").status_code == 503
    assert client.post("/api/services/nope/unload").status_code == 404


def test_unload_all_reports_each_service(world, client):
    world.fakes["chatterbox"].loaded = ["turbo"]
    world.fakes["qwen-tts"].busy = True
    world.stop("framepack")
    got = rows(client.post("/api/unload"))
    assert got["chatterbox"]["unloaded"] == ["turbo"]
    assert got["qwen-tts"]["busy"] and got["qwen-tts"]["error"]
    assert "not running" in got["framepack"]["skipped"] and "error" not in got["framepack"]
    assert "chatterbox" not in rows(client.post("/api/unload?keep=chatterbox"))
    assert client.post("/api/unload?keep=nope").status_code == 404


def test_gpu_requests_free_the_others_first(world, client):
    world.fakes["qwen-image"].loaded = ["gguf-q4_k_m"]
    world.stop("framepack")  # one that isn't running doesn't get in the way
    r = client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, files={"ref_audio": ("a.wav", b"sound", "audio/wav")})
    assert r.status_code == 200 and r.content == b"sound" and r.headers["content-type"] == "audio/wav"
    assert r.headers["x-tts-metadata"].startswith("%7B")
    assert r.headers["x-gpu-freed"] == "Qwen Image" and "x-gpu-warning" not in r.headers
    assert world.log[-1] == "run chatterbox" and "unload chatterbox" not in world.log
    assert sorted(world.log[:-1]) == [
        "unload ace-step", "unload qwen-chat", "unload qwen-image", "unload qwen-tts", "unload stable-audio", "unload stable-diffusion", "unload wan"]
    assert world.fakes["chatterbox"].loaded == ["turbo"] and world.fakes["qwen-image"].loaded == []


def test_every_route_takes_its_turn(world, client):
    client.post("/v1/chat/completions", json={})
    client.post("/api/stable-diffusion/txt2img", json={})
    assert world.log.index("run qwen-chat") < world.log.index("unload qwen-chat") < world.log.index("run stable-diffusion")


def test_freeing_can_be_turned_off(world, client, make_world):
    client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, headers={"X-Free-GPU": "0"})
    assert world.log == ["run chatterbox"]
    other = make_world(free_gpu=False)
    with TestClient(other.app) as c:
        c.post("/api/chatterbox/tts/turbo", data={"text": "hi"})
        assert other.log == ["run chatterbox"]
        c.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, headers={"X-Free-GPU": "1"})
        assert "unload framepack" in other.log


def test_two_services_side_by_side(world, client):
    """Character asks for this. Every other request is treated as if it didn't exist."""
    share = {"X-Share-GPU": "qwen-tts"}

    def ran(request):
        world.log.clear()
        assert request().status_code == 200
        return {line.removeprefix("unload ") for line in world.log if line.startswith("unload")}

    chat = lambda headers=None: client.post("/v1/chat/completions", json={}, headers=headers)
    speak = lambda headers=None, service="qwen-tts": client.post(f"/api/{service}/tts/turbo", data={"text": "hi"}, headers=headers)
    everyone = {s.id for s in world.hub.services.values() if s.uses_gpu}

    assert "qwen-chat" in ran(lambda: speak(share))     # no room was left for it yet
    assert "qwen-tts" in ran(lambda: chat(share))       # begins: what was loaded before may be too much
    for _ in range(2):
        assert ran(lambda: speak(share)) == ran(lambda: chat(share)) == everyone - {"qwen-chat", "qwen-tts"}

    assert ran(chat) == everyone - {"qwen-chat"}        # Qwen Chat's own page
    assert "qwen-chat" in ran(lambda: speak(share))     # it is over
    ran(lambda: chat(share))
    assert ran(speak) == everyone - {"qwen-tts"}        # Qwen TTS's own page
    ran(lambda: chat(share))
    assert ran(lambda: speak(service="chatterbox")) == everyone - {"chatterbox"}
    ran(lambda: chat(share))
    assert "qwen-tts" in ran(lambda: chat({"X-Share-GPU": "chatterbox"}))  # another voice, another partner
    assert "qwen-chat" not in ran(lambda: speak({"X-Share-GPU": "chatterbox"}, "chatterbox"))
    client.post("/api/unload")
    assert "qwen-chat" in ran(lambda: speak({"X-Share-GPU": "chatterbox"}, "chatterbox"))
    assert ran(lambda: chat({"X-Share-GPU": "nonsense"})) == everyone - {"qwen-chat"}
    assert "x-share-gpu" not in client.put("/api/qwen-tts/echo/a", headers=share).json()["headers"]


def test_requests_that_need_no_gpu_free_nothing(world, client):
    client.get("/api/chatterbox/info")
    client.post("/api/chatterbox/unload")
    assert world.log == ["unload chatterbox"]


def test_forwarding_is_transparent(client):
    r = client.put("/api/qwen-tts/echo/a%2Fb%20c?x=1&x=2", content="body", headers={
        "X-Custom": "kept", "Cookie": "session=1", "Origin": "http://studio", "Authorization": "Bearer theirs"})
    got = r.json()
    assert got["method"] == "PUT" and got["path"] == "/api/echo/a%2Fb%20c" and got["query"] == "x=1&x=2" and got["body"] == "body"
    assert got["headers"]["x-custom"] == "kept" and got["headers"]["authorization"] == "Bearer theirs"
    assert "cookie" not in got["headers"] and "origin" not in got["headers"] and got["headers"]["host"].startswith("qwen-tts")
    # The service's own errors come back as they are.
    r = client.post("/api/chatterbox/tts/turbo", data={})
    assert r.status_code == 422 and r.json()["detail"][0]["loc"] == ["body", "text"]


def test_forwarding_errors(world, client):
    world.stop("qwen-tts")
    r = client.get("/api/qwen-tts/info")
    assert r.status_code == 503 and r.json()["detail"] == "Qwen TTS is not running"
    assert client.get("/api/nope/x").status_code == 404 and client.get("/api/chatterboxes").status_code == 404


def test_the_embedded_ui_sees_the_address_it_is_seen_at(world):
    with TestClient(world.embed, base_url="http://studio:7860") as c:
        got = c.get("/file=a%20b.png", headers={"Cookie": "ai_studio_session=x; theme=dark"}).json()
        assert got["path"] == "/file=a%20b.png" and got["headers"]["cookie"] == "theme=dark"
        assert got["headers"]["host"] == "studio:7860" and got["headers"]["x-forwarded-proto"] == "http"
        assert c.post("/sdapi/v1/txt2img", json={}).status_code == 200 and world.log[-1] == "run stable-diffusion" and len(world.log) == 9


def test_an_embedded_ui_can_be_somewhere_else(world):
    """Draw's service answers the API, and ExcaliDash, in a container of its own, has the pages."""
    world.transport.fakes["draw-web"] = world.fakes["wan"]
    with TestClient(create_embed_app(world.hub, world.hub.services["draw"], world.preferences)) as c:
        assert c.put("/api/echo/x", content="hi").json()["body"] == "hi"
        world.stop("draw-web")
        r = c.get("/api/echo/x")
        assert r.status_code == 503 and "Draw is not running" in r.text


def test_the_password(make_world):
    world = make_world(password="me:secret")
    with TestClient(world.app) as c:
        assert c.get("/api/health").status_code == 200
        for path in ("/", "/api/status", "/docs", "/openapi.json", "/api/chatterbox/info"):
            assert c.get(path).status_code == 401
        assert c.get("/api/status", auth=("me", "wrong")).status_code == 401
        # It is not handed to the services.
        r = c.get("/api/qwen-tts/echo/x", auth=("me", "secret"))
        assert r.status_code == 200 and "authorization" not in r.json()["headers"]
        cookie = r.headers["set-cookie"]
        assert "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Secure" not in cookie
        # OpenAI and Anthropic clients send a key, and get no session.
        c.cookies.clear()
        for headers in ({"Authorization": "Bearer secret"}, {"x-api-key": "secret"}):
            r = c.get("/api/qwen-tts/echo/x", headers=headers)
            assert r.status_code == 200 and "set-cookie" not in r.headers and not {"authorization", "x-api-key"} & r.json()["headers"].keys()
        assert c.get("/api/status", headers={"x-api-key": "me:secret"}).status_code == 401
    session = cookie.split(";")[0]
    with TestClient(world.embed) as c:  # the other port: only the cookie gets there
        assert c.get("/file=x").status_code == 401
        assert c.get("/file=x", headers={"Cookie": session}).status_code == 200
        for forged in (session + "0", session.replace("=", "=9"), "ai_studio_session=", "ai_studio_session=9999999999.x"):
            assert c.get("/file=x", headers={"Cookie": forged}).status_code == 401
    with TestClient(make_world(password="me:other").embed) as c:
        assert c.get("/file=x", headers={"Cookie": session}).status_code == 401


def test_other_websites_cannot_use_it(world, client):
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert client.post("/api/unload", headers=cross).status_code == 403 and world.log == []
    assert client.get("/api/health", headers=cross).status_code == 200  # a link to it still works
    assert client.post("/api/unload", headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_web_ui(make_world, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>AI Studio</title>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    (tmp_path / "assets" / "app-1a2b.js").write_text("1")
    with TestClient(make_world(web_dir=tmp_path).app) as c:
        r = c.get("/")
        assert "AI Studio" in r.text and r.headers["cache-control"] == "no-cache"
        assert "immutable" in c.get("/assets/app-1a2b.js").headers["cache-control"]
        assert c.get("/favicon.svg").status_code == 200 and c.get("/nope").status_code == 404
        assert c.get("/api/health").json()["ok"] and c.get("/api/chatterbox/info").status_code == 200


@pytest.mark.parametrize("password", ["", "me:pw"])
def test_a_client_that_leaves_gives_up_its_place_in_the_queue(make_world, password):
    world = make_world(password=password)
    waiting = world.hub.gate.waiting
    world.fakes["qwen-image"].busy = True  # so the request has to wait for it
    auth = tuple(password.split(":")) if password else None
    with serve(world.app) as port, httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, auth=auth) as client:
        with pytest.raises(httpx.ReadTimeout):
            client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, timeout=0.5)
        assert waiting["chatterbox"] == 1
        eventually(lambda: not waiting["chatterbox"])
        assert "run chatterbox" not in world.log
        world.fakes["qwen-image"].busy = False
        assert client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, timeout=5).status_code == 200
