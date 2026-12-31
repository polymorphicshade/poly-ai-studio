import io
import json
import subprocess
import zipfile
from urllib.parse import parse_qs

from conftest import sheet, sprite
from fastapi.testclient import TestClient


def create(world, **options):
    response = world.client.post("/api/games", json={"name": "My Game"} | options)
    assert response.status_code == 201, response.text
    return response.json()


def get(world, game="my-game"):
    return world.client.get(f"/api/games/{game}").json()


def scene(world, text=None, game="my-game"):
    file = world.folder / game / "project" / "main.tscn"
    if text is not None:
        file.write_text(text)
    return file.read_text("utf-8")


def build(world, **options):
    made = world.client.post("/api/games/my-game/builds", json=options)
    assert made.status_code == 202, made.text
    return world.until(lambda: next((b for b in get(world)["builds"] if b["id"] == made.json()["id"] and b["state"] in ("ready", "failed")), None))


def test_a_new_game(world):
    made = create(world, name='The "best" game', description="A game about frogs", agent={"cli": "claude", "provider": "anthropic", "model": "m", "work": "elsewhere"})
    assert made["id"] == "the-best-game" and made["error"] is None and made["agent"] == "i1" and not made["changed"]
    assert made["assets"] == {"provider": "anthropic", "model": "m"} and [v["title"] for v in made["versions"]] == ['New game: The "best" game']
    asked = world.services.instances["i1"]
    assert asked["game"] == "the-best-game" and "A game about frogs" in asked["prompt"] and "work" not in asked and asked["start"] is True
    project = world.folder / "the-best-game" / "project"
    assert 'config/name="The \\"best\\" game"' in (project / "project.godot").read_text("utf-8") and (project / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert '"studio.games.the-best-game"' in (project / "export_presets.cfg").read_text("utf-8")
    assert (project / ".git").read_text() == "gitdir: ../history.git\n"  # good on the server and for the agent
    assert subprocess.run(["git", "-c", "safe.directory=*", "status", "--porcelain"], cwd=project, capture_output=True, text=True).stdout == ""

    waiting = create(world, name="Waiting", description="Like the picture", agent={"provider": "local"}, start=False)
    assert waiting["agent"] == "i2" and world.services.instances["i2"]["start"] is False
    world.client.delete("/api/games/waiting")

    assert create(world)["agent"] is None and create(world)["id"] == "my-game-2"
    assert {g["id"] for g in world.client.get("/api/games").json()} == {"the-best-game", "my-game", "my-game-2"}
    world.services.refuse = "Choose one of OpenRouter's models"
    refused = create(world, name="Other", agent={"provider": "openrouter"})
    assert refused["error"] == "Choose one of OpenRouter's models" and refused["agent"] is None  # but the game is there
    world.services.refuse = None
    assert world.client.post("/api/games/other/agent", json={"cli": "opencode"}).json()["agent"] == "i2"
    assert world.client.post("/api/games/other/agent", json={"cli": "claude"}).json()["agent"] and "i2" not in world.services.instances

    assert world.client.delete("/api/games/the-best-game").status_code == 204
    assert "i1" not in world.services.instances and not (world.folder / "the-best-game").exists()
    assert world.client.get("/api/games/the-best-game").status_code == 404
    assert create(world, name="The best game")["id"] == "the-best-game-2"  # otherwise its agent would go on with the old conversation
    assert world.client.post("/api/games", json={"name": " "}).status_code == 422


def test_versions(world):
    create(world)
    url = "/api/games/my-game/versions"
    assert world.client.post(url, json={"title": "Nothing"}).json() == {"saved": None}
    first = scene(world)
    scene(world, "second")
    assert get(world)["changed"]
    assert world.client.post(url, json={"title": "A second one\nwith more"}).json()["saved"]["title"] == "A second one with more"
    scene(world, "third")
    (world.folder / "my-game" / "project" / "new.gd").write_text("x")
    versions = world.client.get(url).json()
    after = world.client.post(f"{url}/{versions[1]['id']}/restore").json()
    assert [v["title"] for v in after["versions"]] == ["Back to: New game: My Game", "Before going back", "A second one with more", "New game: My Game"]
    assert scene(world) == first and not (world.folder / "my-game" / "project" / "new.gd").exists() and not after["changed"]
    assert world.client.post(f"{url}/nothing/restore").status_code == 404

    world.until(lambda: get(world)["versions"][0]["picture"])
    assert world.client.get(f"{url}/latest/preview").content.startswith(b"\x89PNG")
    project = zipfile.ZipFile(io.BytesIO(world.client.get(f"{url}/{versions[0]['id']}/project").content))
    assert project.read("my-game/main.tscn") == b"second" and "my-game/project.godot" in project.namelist()


def test_nothing_in_a_game_changes_how_git_works(world):
    """What an agent leaves in the folder is only ever content."""
    create(world)
    project = world.folder / "my-game" / "project"
    (project / ".git").write_text("gitdir: /somewhere/else\n")
    (project / ".gitattributes").write_text("*.tscn filter=evil diff=evil\n")
    scene(world, "second")
    assert world.client.post("/api/games/my-game/versions", json={"title": "x"}).json()["saved"]
    addon = project / "addons" / "x"
    (addon / ".git").mkdir(parents=True)
    refused = world.client.post("/api/games/my-game/versions", json={"title": "x"})
    assert refused.status_code == 409 and "addons/x/.git" in refused.json()["detail"]


def test_what_an_agent_forgot_to_save(world):
    create(world)
    studio = world.client.app.state.studio
    look = lambda: world.client.portal.call(studio.look_at, studio.store.get("my-game"))  # noqa: E731
    look()
    scene(world, "second")
    studio.config.autosave = 1000
    look(), look()
    assert len(get(world)["versions"]) == 1  # not yet: it may go on
    studio.config.autosave = 0
    scene(world, "third")
    look()
    assert len(get(world)["versions"]) == 1  # it has just changed
    look()
    assert [v["title"] for v in get(world)["versions"]][0] == "Saved automatically" and not get(world)["changed"]


def test_exporting(world):
    create(world)
    made = build(world, platform="windows")
    assert made["state"] == "ready" and made["url"] is None and made["size"] and made["version"] == get(world)["versions"][0]["id"]
    request = next(a for a in world.godot.asked if a["op"] == "export")
    assert request["platform"] == "windows" and request["name"] == "my-game" and "[preset.0]" in request["presets"] and "project.godot" in request["files"]
    download = world.client.get(f"/api/games/my-game/builds/{made['id']}/file")
    assert zipfile.ZipFile(io.BytesIO(download.content)).namelist()[0] == "my-game.exe" and 'filename="my-game-windows.zip"' in download.headers["content-disposition"]
    count = len(world.godot.asked)
    build(world, platform="windows")
    assert len([a for a in world.godot.asked[count:] if a["op"] == "export"]) == 0  # the same files

    scene(world, "broken")
    failed = build(world, platform="linux")
    assert failed["state"] == "failed" and failed["error"] == "SCRIPT ERROR: it is broken" and failed["log"] == "all of it" and failed["version"] is None
    old = get(world)["versions"][-1]["id"]
    assert build(world, platform="linux", version=old)["state"] == "ready"
    for n in range(5):
        scene(world, f"number {n}")
        build(world, platform="web")
    assert len([b for b in get(world)["builds"] if b["platform"] == "web"]) == 3
    assert world.client.post("/api/games/my-game/builds", json={"platform": "amiga"}).status_code == 422
    again = world.make()
    assert {b["id"] for b in TestClient(again).get("/api/games/my-game").json()["builds"]} >= {made["id"]}


def test_playing_in_a_browser(world):
    create(world)
    scene(world, "one")
    one = build(world)
    page = world.client.get(f"/api/{one['url']}")
    assert page.text == "one" and page.headers["content-type"].startswith("text/html")
    # Like a page from another website, so that a game can't use AI Studio
    assert page.headers["content-security-policy"].startswith("sandbox ") and "allow-same-origin" not in page.headers["content-security-policy"]
    assert page.headers["access-control-allow-origin"] == "*"
    folder = f"/api/{one['url'].rpartition('/')[0]}"
    wasm = world.client.get(f"{folder}/index.wasm")
    assert wasm.content == b"wasm" * 1000 and wasm.headers["content-encoding"] == "gzip" and wasm.headers["content-type"] == "application/wasm"
    assert world.client.get(f"{folder}/index.wasm", headers={"accept-encoding": "identity"}).content == b"wasm" * 1000
    for bad in (f"{folder}/build.json", f"{folder}/..%2fbuild.json", f"{folder}/out.txt", "/api/play/x/index.html", f"/api/play/{'é' * 20}/index.html"):
        assert world.client.get(bad).status_code == 404, bad
    assert not (world.folder / "my-game" / "out.txt").exists() and not (world.folder / "out.txt").exists()

    game = world.client.put("/api/games/my-game/link", json={"build": one["id"]}).json()
    link = f"/api/{game['link']['url']}"
    assert world.client.get(link).text == "one" and world.client.get("/api/games").json()[0]["published"]
    scene(world, "two")
    two = build(world)
    assert world.client.get(link).text == "one"  # until it is replaced
    game = world.client.put("/api/games/my-game/link", json={"build": two["id"]}).json()
    assert f"/api/{game['link']['url']}" == link and world.client.get(link).text == "two"
    assert world.client.get(f"/api/{one['url']}").status_code == 404  # who had the link knew this address
    shown = next(b for b in game["builds"] if b["id"] == two["id"])
    assert world.client.delete("/api/games/my-game/link").json()["link"] is None
    assert world.client.get(link).status_code == 404 and world.client.get(f"/api/{shown['url']}").status_code == 404
    assert world.client.get(f"/api/{get(world)['builds'][0]['url']}").status_code == 200  # for you, it is still there
    assert world.client.put("/api/games/my-game/link", json={"build": build(world, platform="linux")["id"]}).status_code == 404


def test_a_game_can_be_muted(world):
    create(world)
    scene(world, "<!DOCTYPE html><html><head><title>Godot</title></head><body><header>Hi</header></body></html>")
    page = world.client.get(f"/api/{build(world)['url']}")
    assert page.headers["content-type"] == "text/html; charset=utf-8" and page.headers["content-security-policy"].startswith("sandbox ")
    before, _, rest = page.text.partition("<script>")
    script, _, after = rest.partition("</script>")
    assert before == "<!DOCTYPE html><html><head>" and "AudioNode.prototype.connect" in script  # before anything of Godot
    assert after == "<title>Godot</title></head><body><header>Hi</header></body></html>"


def model(world, state):
    return world.until(lambda: next((m for m in world.client.get("/api/games/my-game/models").json() if m["state"] == state), None))


def test_who_builds_them(world):
    from godot_studio.assets import agent_settings

    assert agent_settings(None) == agent_settings({"provider": "own", "model": "m"}) == agent_settings({"provider": "local", "model": ""}) == {"provider": "local"}
    assert agent_settings({"cli": "claude", "provider": "local", "model": "owner/name-GGUF"}) == {"provider": "local", "model": "owner/name-GGUF"}
    assert agent_settings({"cli": "shell", "provider": "openrouter", "model": "a/b"}) == {"provider": "local"}


def test_models_from_blender(world):
    create(world, assets={"provider": "anthropic"})
    url = "/api/games/my-game/models"
    assert world.client.post(url, json={"name": "Old Tree", "description": "With an owl"}).json()["state"] == "building"
    world.until(lambda: world.services.projects.get("p1", {}).get("run", {}).get("state") == "running")
    assert world.client.post(url, json={"name": "old tree", "description": "Bigger"}).status_code == 409
    asked = next(b for m, p, b in world.services.calls if p.endswith("/run"))
    assert "With+an+owl" in asked and "metres" in asked and world.services.projects["p1"]["settings"] == {"provider": "anthropic"}
    world.services.finish("p1")
    made, file = model(world, "ready"), world.folder / "my-game" / "project" / "models" / "old-tree.glb"
    assert made["file"] == "models/old-tree.glb" and made["project"] == "p1" and file.read_bytes() == b"glTFv1" and get(world)["changed"]

    world.client.post(url, json={"name": "Old Tree", "description": "Bigger"})
    world.until(lambda: world.services.projects["p1"]["run"]["state"] == "running")
    assert world.services.calls[-1][2] == "prompt=Bigger" or any(b == "prompt=Bigger" for _, _, b in world.services.calls)
    world.services.finish("p1")
    model(world, "ready")
    assert file.read_bytes() == b"glTFv2" and len(world.services.projects) == 1

    world.services.projects["p1"]["versions"].insert(0, {"id": "by-hand"})
    assert world.client.post(f"{url}/old-tree/update").json()["state"] == "ready" and file.read_bytes() == b"glTFby-hand"
    assert world.client.post(url, json={"name": "Copy", "project": "p1"}).json()["state"] == "ready"
    assert world.client.post(url, json={"name": "Copy", "project": "nothing"}).status_code == 404
    assert world.client.delete(f"{url}/old-tree").status_code == 204 and not file.exists() and "p1" in world.services.projects

    world.services.fail = True
    world.client.post(url, json={"name": "Cloud", "description": "Fluffy"})
    world.until(lambda: world.services.projects.get("p2", {}).get("run", {}).get("state") == "running")
    world.services.finish("p2")
    assert model(world, "failed")["error"] == "I couldn't do it"
    for bad in ({"name": "x"}, {"name": "x", "description": "a", "project": "p1"}, {"name": "x", "project": "../x"}):
        assert world.client.post(url, json=bad).status_code == 422, bad


def test_models_are_followed_after_a_restart(world):
    create(world)
    world.client.post("/api/games/my-game/models", json={"name": "Tree", "description": "x"})
    world.until(lambda: world.services.projects.get("p1", {}).get("run", {}).get("state") == "running")
    world.until(lambda: json.loads((world.folder / "my-game" / "game.json").read_text())["models"][0]["project"])
    with TestClient(world.make()) as again:
        world.services.finish("p1")
        world.until(lambda: again.get("/api/games/my-game").json()["models"][0]["state"] == "ready")


SPRITES = "/api/games/my-game/sprites"


def order(world, count=1, project="k1", **options):
    """Orders pixel art, and returns the request that its model gets."""
    answer = world.client.post(SPRITES, json=options)
    assert answer.status_code == 200 and answer.json()["state"] == "building", answer.text
    asked = lambda: [c for c in world.services.pixel.get(project, {}).get("chat", []) if c["role"] == "user"]  # noqa: E731
    text = world.until(lambda: asked()[count - 1] if len(asked()) == count else None)["text"]
    return parse_qs(text)["prompt"][0] if text.startswith("prompt=") else text


def made(world, name, state="ready"):
    return world.until(lambda: next((s for s in world.client.get(SPRITES).json() if s["slug"] == name and s["state"] == state), None))


def test_pixel_art(world):
    create(world, assets={"provider": "anthropic"})
    asked = order(world, name="Blue Knight", description="With a {short} sword, 48x48")
    assert "Blue Knight" in asked and "{short}" in asked and "Result: 12.1" in asked and world.services.pixel["k1"]["settings"] == {"provider": "anthropic"}
    assert world.client.post(SPRITES, json={"name": "blue knight", "description": "Bigger"}).status_code == 409
    world.services.make(sprite(48, 48, b"first"), sprite(48, 48, b"second"), said="He looks right.\n\n**Result: 2.1**")
    knight, folder = made(world, "blue-knight"), world.folder / "my-game" / "project" / "pixel_art"
    assert knight["pictures"] == [{"file": "pixel_art/blue-knight.png", "width": 48, "height": 48, "frames": None, "animations": {}}] and knight["note"] == "He looks right."
    assert (folder / "blue-knight.png").read_bytes().endswith(b"second") and get(world)["changed"]
    (folder / "blue-knight.png").write_bytes(b"what an agent did")
    assert world.client.get(f"{SPRITES}/blue-knight/pictures/1").content.endswith(b"second") and world.client.get(f"{SPRITES}/blue-knight/pictures/2").status_code == 404

    asked = order(world, 2, name="Blue Knight", description="With a red cape")
    assert asked.startswith("With a red cape") and "changed: 2.1\n" in asked and "stay as they are" in asked
    world.services.make(sprite(48, 48, b"red"), said="I forgot to name it")
    made(world, "blue-knight")
    assert (folder / "blue-knight.png").read_bytes().endswith(b"red") and len(world.services.pixel) == 1  # what was made last counts then

    order(world, 3, name="Blue Knight", description="Better")
    world.services.make(said="I don't know how")
    assert made(world, "blue-knight", "failed")["error"] == "I don't know how" and (folder / "blue-knight.png").is_file()
    assert world.client.delete(f"{SPRITES}/blue-knight").status_code == 204 and list(folder.iterdir()) == [] and list((world.folder / "my-game" / "sprites").iterdir()) == []
    for bad in ({"name": "x"}, {"name": "x", "description": "a", "picture": "1.1"}, {"name": "x", "picture": "../1"}):
        assert world.client.post(SPRITES, json=bad).status_code == 422, bad


def test_several_in_one_order(world):
    create(world)
    order(world, name="Potions", description="Red, green and blue")
    world.services.make(*(sprite(24, 24, c) for c in (b"r", b"g", b"b")), said="Results: {}.")
    assert [p["file"] for p in made(world, "potions")["pictures"]] == [f"pixel_art/potions_{i}.png" for i in (1, 2, 3)]
    order(world, 2, name="Potions", description="Only the blue one")
    world.services.make(said="Result: 3.1")
    made(world, "potions")
    folder = world.folder / "my-game" / "project" / "pixel_art"
    assert [f.name for f in folder.iterdir()] == ["potions.png"] and (folder / "potions.png").read_bytes().endswith(b"b")


def test_animations(world):
    create(world)
    order(world, name="Knight", description="Blue")
    world.services.make(sprite(16, 16), said="Result: {}")
    made(world, "knight")
    assert world.client.post(SPRITES, json={"name": "Knight walking", "description": "x", "like": "Nobody"}).status_code == 404
    asked = order(world, project="k2", name="Knight walking", description="6 frames", like="Knight")
    assert "Start from this picture" in asked and "thing: 1.1\n" in asked
    world.services.make(sprite(32, 32), layout=sheet(["anim"], 4), project="k2", said="Result: {}")
    walking = made(world, "knight-walking")["pictures"][0]
    assert walking["frames"] == "pixel_art/knight-walking.tres" and walking["animations"] == {"default": 4} and (walking["width"], walking["height"]) == (16, 16)
    text = (world.folder / "my-game" / "project" / walking["frames"]).read_text()
    assert text.startswith('[gd_resource type="SpriteFrames" format=3]') and 'path="res://pixel_art/knight-walking.png"' in text and "region = Rect2(48, 0, 16, 16)" in text
    assert '"name": &"default"' in text and '"speed": 8.0' in text and text.count("SubResource(") == 4

    world.services.runs.clear()  # its history is only so long
    asked = order(world, project="k3", name="Knight jumping", description="Up", like="knight-walking")
    assert 'filename="knight-walking.png"' in asked and "a sheet of 4 frames" in asked
    world.services.make(sprite(32, 32), layout=sheet(["down", "up"], 2), project="k3", said="Result: {}")
    assert made(world, "knight-jumping")["pictures"][0]["animations"] == {"down": 2, "up": 2}


def test_pixel_art_that_is_there(world):
    create(world)
    order(world, name="Knight", description="Blue")
    world.services.make(sprite(16, 16, b"a"), sprite(16, 16, b"b"), said="Result: 1.1")
    made(world, "knight")
    world.services.pixel["k1"]["chat"].append({"role": "assistant", "text": "Now this one. Result: 2.1", "error": None})
    assert world.client.post(f"{SPRITES}/knight/update").json()["state"] == "ready"
    file = world.folder / "my-game" / "project" / "pixel_art" / "knight.png"
    assert file.read_bytes().endswith(b"b")
    taken = world.client.post(SPRITES, json={"name": "Mine", "picture": "1.1"}).json()
    assert taken["state"] == "ready" and taken["project"] is None and file.with_name("mine.png").read_bytes().endswith(b"a")
    assert world.client.post(f"{SPRITES}/mine/update").status_code == 404 and world.client.post(SPRITES, json={"name": "Mine", "picture": "9.1"}).status_code == 404
    assert "changed: 1.1\n" in order(world, project="k2", name="Mine", description="Bigger")


def test_pixel_art_after_a_restart(world):
    create(world)
    order(world, name="Knight", description="Blue")
    world.until(lambda: json.loads((world.folder / "my-game" / "game.json").read_text())["sprites"][0]["project"])
    with TestClient(world.make()) as again:
        world.services.pixel["k1"]["run"]["state"] = "idle"  # that service was restarted, too, and has forgotten about it
        assert world.until(lambda: next((s for s in again.get(SPRITES).json() if s["state"] == "failed"), None))["error"] == "Nothing was made"


def test_what_a_model_says_at_the_end():
    from godot_studio.sprites import results

    assert results("Two of them.\nResult: 12.1, 13.2") == results("**Result:** `12.1` and 13.2.") == ["12.1", "13.2"]
    assert results("Result: 1.1\nI changed it.\nResult: 2.1#3") == ["2.1"] and results("The result is good") == results("") == []


def test_without_godot(world):
    assert world.client.get("/api/options").json()["problem"] is None
    world.client.app.state.studio.godot.place = "127.0.0.1:9"
    create(world)
    assert "docker compose up -d godot-worker" in world.client.get("/api/options").json()["problem"]
    assert "docker compose up -d godot-worker" in build(world)["error"]
