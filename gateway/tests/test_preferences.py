import json

import pytest
from fastapi.testclient import TestClient

from gateway.preferences import Preferences

NO_KEYS = {"anthropic": False, "openrouter": False}
HTML = {"Accept": "text/html,*/*"}


@pytest.fixture()
def file(tmp_path):
    return tmp_path / "gateway" / "settings.json"


def bearer(password):
    return {"Authorization": f"Bearer {password}"}


def speak(client, **headers):
    return client.post("/api/chatterbox/tts/turbo", data={"text": "hi"}, headers={k.replace("_", "-"): v for k, v in headers.items()})


def test_auto_unload(make_world, file):
    world = make_world(settings_file=file)
    with TestClient(world.app) as c:
        assert c.get("/api/settings").json() == {"auto_unload": True, "attachment_mb": 100, "password": False, "password_from_env": False, "keys": NO_KEYS}
        assert c.patch("/api/settings", json={"auto_unload": False}).json()["auto_unload"] is False
        speak(c)
        assert world.log == ["run chatterbox"]
        world.fakes["qwen-tts"].busy = True  # it doesn't wait for the others either
        speak(c)
        assert world.log == ["run chatterbox"] * 2
        world.fakes["qwen-tts"].busy = False
        speak(c, X_Free_GPU="1")
        assert "unload framepack" in world.log
        c.patch("/api/settings", json={"auto_unload": True})
        world.log.clear()
        speak(c)
        assert len(world.log) == 9


def test_the_embedded_ui_follows_auto_unload(make_world):
    world = make_world()
    world.preferences.change(auto_unload=False)
    with TestClient(world.embed) as c:
        c.post("/sdapi/v1/txt2img", json={})
        assert world.log == ["run stable-diffusion"]


def test_settings_survive_a_restart(make_world, file):
    make_world(settings_file=file).preferences.change(auto_unload=False, password="open sesame")
    assert "sesame" not in file.read_text()
    with TestClient(make_world(settings_file=file).app) as c:
        assert c.get("/api/settings").status_code == 401
        assert c.get("/api/settings", headers=bearer("open sesame")).json() == {"auto_unload": False, "attachment_mb": 100, "password": True, "password_from_env": False, "keys": NO_KEYS}
    # FREE_GPU in .env only counts until the setting is changed.
    assert not Preferences(file, auto_unload=True).auto_unload
    assert not Preferences(file.with_name("other.json"), auto_unload=False).auto_unload


def test_setting_changing_and_removing_the_password(make_world, file):
    world = make_world(settings_file=file)
    with TestClient(world.app) as owner, TestClient(world.app) as other, TestClient(world.embed) as webui:
        assert other.get("/api/status").status_code == 200
        r = owner.patch("/api/settings", json={"password": " first "})
        assert r.json()["password"] is True and "HttpOnly" in r.headers["set-cookie"]
        assert owner.get("/api/status").status_code == 200  # still signed in
        for c in (other, webui):
            assert c.get("/api/status").status_code == 401
        assert other.patch("/api/settings", json={"password": ""}).status_code == 401
        for ok in ({"headers": bearer("first")}, {"headers": {"x-api-key": "first"}}, {"auth": ("anyone", "first")}):
            assert other.get("/api/status", **ok).status_code == 200
            other.cookies.clear()
        for wrong in ({"headers": bearer("second")}, {"headers": {"x-api-key": ""}}, {"auth": ("first", "x")}, {"headers": {"Authorization": "Basic %%%"}}):
            assert other.get("/api/status", **wrong).status_code == 401

        old = dict(owner.cookies)
        assert owner.patch("/api/settings", json={"password": "sécond:pärt"}).status_code == 200
        assert owner.get("/api/status").status_code == 200
        assert other.get("/api/status", headers=bearer("first")).status_code == 401
        other.cookies.update(old)
        assert other.get("/api/status").status_code == 401  # a new password ends the sessions
        assert other.get("/api/status", auth=("me", "sécond:pärt")).status_code == 200

        assert owner.patch("/api/settings", json={"auto_unload": False}).json()["password"] is True  # left as it is
        assert owner.patch("/api/settings", json={"password": ""}).json()["password"] is False
        assert webui.get("/file=x").status_code == 200
        assert json.loads(file.read_text())["password"] is None


def test_signing_in(make_world):
    world = make_world(password="me:secret")
    with TestClient(world.app) as c, TestClient(world.embed) as webui:
        for client in (c, webui):
            page = client.get("/", headers=HTML)
            assert page.status_code == 401 and 'type="password"' in page.text and "Basic" not in page.headers["www-authenticate"]
            assert client.get("/api/status").json()["detail"].startswith("Password needed")
            assert client.post("/api/login", json={"password": "wrong"}).status_code == 401
            for nonsense in (b"", b"[]", b"{}", b'{"password": 1}', b"\xff", b"x" * 50_000):
                assert client.post("/api/login", content=nonsense).status_code == 400
            assert client.post("/api/login", json={"password": "secret"}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
            assert client.get("/file=x").status_code == 401
            assert client.post("/api/login", json={"password": "secret"}).status_code == 204
        assert c.get("/api/status").status_code == 200 and webui.get("/file=x").status_code == 200
    with TestClient(make_world().app) as c:  # without a password there is nothing to sign in to
        assert c.post("/api/login", json={"password": "x"}).status_code == 204


def test_a_password_in_env_cannot_be_changed(make_world, file):
    make_world(settings_file=file).preferences.change(password="own")
    with TestClient(make_world(settings_file=file, password="me:env").app) as c:
        c.headers.update(bearer("env"))
        assert c.get("/api/settings").json()["password_from_env"] is True
        for password in ("new", ""):
            assert c.patch("/api/settings", json={"password": password}).status_code == 409
        assert c.patch("/api/settings", json={"auto_unload": False}).status_code == 200
        assert c.get("/api/settings", headers=bearer("own")).status_code == 401


def test_a_password_nobody_can_type_is_refused(client):
    for password in ("a\nb", "x" * 201):
        assert client.patch("/api/settings", json={"password": password}).status_code == 422
    assert client.patch("/api/settings", json={"password": "   "}).json()["password"] is False


@pytest.mark.parametrize("text", ["{", "[]", '{"password": {"salt": "00"}}', '{"password": "plain"}'])
def test_a_broken_file_does_not_open_the_door(file, text):
    file.parent.mkdir()
    file.write_text(text)
    with pytest.raises(SystemExit, match="can't be read"):
        Preferences(file)


def test_what_cannot_be_stored_does_not_count(make_world, tmp_path):
    (tmp_path / "taken").write_text("a file where the folder should be")
    world = make_world(settings_file=tmp_path / "taken" / "settings.json")
    with TestClient(world.app) as c:
        r = c.patch("/api/settings", json={"password": "x", "auto_unload": False})
        assert r.status_code == 500 and "stored" in r.json()["detail"]
        assert c.get("/api/settings").json() == {"auto_unload": True, "attachment_mb": 100, "password": False, "password_from_env": False, "keys": NO_KEYS}


def test_a_shared_game_needs_no_password(make_world):
    with TestClient(make_world(password="me:secret").app) as c:
        # The stand-in doesn't have it: what counts is that the question gets there.
        assert c.get("/api/godot/play/0123456789abcdefghij_-AB/index.html").json() == {"detail": "Not Found"}
        for path in ("/api/godot/games", "/api/godot/play/0123456789abcdefghij_-AB/..%2f..%2fgames"):
            assert c.get(path).status_code == 401, path
        assert c.post("/api/godot/play/0123456789abcdefghij_-AB/index.html").status_code == 401


def test_the_largest_attachment(make_world, file):
    """Services hold to it, whoever asks them, and nobody else can tell them another one."""
    world = make_world(settings_file=file)
    with TestClient(world.app) as c:
        def told(method="POST"):
            return c.request(method, "/api/chatterbox/echo/x", headers={"X-Largest-Attachment": "5"}).json()["headers"].get("x-largest-attachment")

        assert told() == str(100 * 2**20) and told("GET") is None
        assert c.patch("/api/settings", json={"attachment_mb": 7}).json()["attachment_mb"] == 7 and told() == str(7 * 2**20)
        for wrong in (0, -1, 2001, 1.5):
            assert c.patch("/api/settings", json={"attachment_mb": wrong}).status_code == 422
    assert Preferences(file).attachment_mb == 7
