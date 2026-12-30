import io
import json

from conftest import picture, png
from PIL import Image


def test_the_tools(world):
    tools = {t["number"]: t for t in world.client.get("/api/tools").json()}
    assert list(tools) == ["01", "15", "18b", "10t"] and tools["01"]["name"] == "Text to sprite" and tools["18b"]["by_hand"][0]["name"] == "gear.safetensors"
    one = world.client.get("/api/tools/01").json()
    assert [s["key"] for s in one["settings"]] == ["3.subject", "3.style", "3.art_width"] and one["settings"][1]["options"] == ["character", "item sheet"]
    assert world.client.get("/api/tools/99").status_code == 404


def test_running_a_tool(world):
    run = world.run("01", settings={"subject": "a red potion", "3.style": "item"}, seed=5)
    assert run["status"] == "done" and run["number"] == 1 and run["seed"] == 5 and run["settings"]["3.style"] == "item sheet"
    graph = world.comfy.graphs[0]
    assert graph["3"]["inputs"]["subject"] == "a red potion" and graph["4"]["inputs"]["seed"] == 5
    sprite = run["sprites"][0]
    assert sprite["name"] == "1.1" and [f.rpartition("/")[2] for f in sprite["files"]] == ["hero_00001.png", "hero_00001_x8.png"]
    got = world.client.get(run["images"][0])
    assert Image.open(io.BytesIO(got.content)).size == (32, 32) and world.client.get(sprite["files"][1]).status_code == 200
    assert world.client.get(f"/api/runs/{run['id']}/files/../../data/runs.json").status_code == 404
    assert world.client.get("/api/runs/1").json()["id"] == run["id"] and "files" in world.client.get("/api/runs").json()[0]["sprites"][0]


def test_what_is_wrong(world):
    def problem(tool, **settings):
        r = world.client.post(f"/api/tools/{tool}/run", data={"settings": json.dumps(settings)})
        assert r.status_code == 422, r.text
        return r.json()["detail"]

    assert "one of: character, item sheet" in problem("01", style="oil")
    assert "from 0 to 512" in problem("01", art_width=4000)
    assert "no setting colour" in problem("01", colour="red")
    assert "no run 9" in problem("15", **{"2.image": "9.1"})
    assert world.client.post("/api/tools/01/run", data={"settings": "["}).status_code == 422
    assert "Civitai" in world.run("18b")["error"]
    world.comfy.error = "ComfyUI stopped"
    assert world.run("01")["error"] == "ComfyUI stopped"


def test_a_lora_of_ones_own(world):
    (world.config.models_dir / "loras" / "own" / "gear.safetensors").write_bytes(b"weights")
    assert world.run("18b")["status"] == "done" and world.comfy.graphs[0]["1"]["inputs"]["lora_name"] == "own/gear.safetensors"


def test_an_animation_goes_to_another_tool(world):
    first = world.run("15", files=[("sheet.png", png(picture((64, 64))))], settings={"rows": 2, "columns": 2})
    assert first["sprites"][0]["kind"] == "animation" and world.comfy.graphs[0]["2"]["inputs"]["image"].startswith("given_")
    world.run("15", settings={"2.image": "1.1"})  # the whole sheet, with its rows and columns
    assert world.comfy.graphs[1]["4"]["inputs"]["rows"] == 2 and world.comfy.graphs[1]["4"]["inputs"]["columns"] == 2
    world.run("15", settings={"2.image": "1.1#3", "rows": 1, "columns": 1})
    with Image.open(world.config.input_dir / world.comfy.graphs[2]["2"]["inputs"]["image"]) as frame:
        assert frame.size == (16, 16)


def test_stopping(world, held):
    first, second = (world.client.post("/api/tools/01/run").json()["id"] for _ in range(2))
    assert world.client.post(f"/api/runs/{second}/cancel").json()["status"] == "cancelled"
    world.until(f"/api/runs/{first}", lambda run: run["status"] == "running")
    assert world.client.get("/api/health").json()["waiting"] == 1
    assert world.client.post(f"/api/runs/{first}/cancel").json()["status"] == "cancelled"
    assert world.client.delete(f"/api/runs/{first}").status_code == 204 and len(world.client.get("/api/runs").json()) == 1


def test_giving_the_gpu_back(world):
    assert world.client.post("/api/unload").json()["unloaded"] == []
    world.run("01")
    assert world.client.get("/api/health").json()["loaded"]
    assert world.client.post("/api/unload?wait=true").json()["unloaded"] and not world.client.get("/api/health").json()["loaded"]


def test_wan_moves_a_transparent_sprite(world):
    run = world.run("10t", settings={"4.value": "It jumps", "room": 0.15, "loop": False}, seed=3)
    assert run["status"] == "done", run["error"]
    asked = world.wan.asked[0][2]
    assert b"It jumps" in asked and b'name="transparent"' in asked and b"640" in asked
    graph = world.comfy.graphs[0]
    assert "Studio_WanAlpha" not in str(graph) and graph["5"]["class_type"] == "SK_SliceSheet" and graph["7"]["inputs"]["loop"] is False
    assert (graph["9"]["inputs"]["width"], graph["9"]["inputs"]["height"]) == (16, 16)  # 448 pixels, each 28 of them one of the sprite's
    assert not list(world.config.input_dir.glob(".alpha_*"))
    world.wan.running = False
    assert "needs the Wan service" in world.run("10t")["error"]


def test_the_page(world):
    page, script = world.client.get("/").text, world.client.get("/app.js").text
    assert page.index("app.js") < page.index("studio.js") and "boot();" not in script and world.client.get("/studio.js").text == "// added"
    assert [w["id"] for w in world.client.get("/sk/workflows").json()][0] == "01_text"
    assert "tiny.safetensors" in str(world.client.get("/object_info/UNETLoader").json())
    up = world.client.post("/upload/image", files={"image": ("sk_ab_hero.png", png(picture()))}).json()
    assert up["name"] == "sk_ab_hero.png" and up["name"] in str(world.client.get("/object_info/LoadImage").json())
    assert world.client.get("/view", params={"filename": up["name"], "type": "input"}).status_code == 200
    assert world.client.get("/view", params={"filename": "../runs.json", "type": "input"}).status_code == 404
    assert world.client.post("/upload/image", files={"image": ("a.png", b"nothing")}).status_code == 415


def test_the_page_and_others_share_the_list(world):
    def sync(before=None, **now):
        return world.client.post("/studio/sync", json={k: (before or {}).get(k) for k in ("boot", "version", "order")} | {"now": {"page": "p", "visible": True, **now}}).json()

    first = sync()
    assert first["all"] and not first["runs"]
    graph = world.client.get("/sk/workflow/01_text").json()
    graph["3"]["inputs"]["subject"] = "a fox"
    assert world.client.post("/prompt", json={"prompt": graph}).status_code == 400
    pid = world.client.post("/prompt", json={"prompt": graph, "studio": {"wf": "01_text"}}).json()["prompt_id"]
    world.until(f"/api/runs/{pid}", lambda run: run["status"] == "done")
    second = sync(first)
    assert [r["pid"] for r in second["runs"]] == [pid] and second["runs"][0]["summary"] == "a fox" and not sync(second)["runs"]
    assert world.client.post("/api/show", json={"picture": "1.1"}).status_code == 204
    assert sync(second)["orders"] == [{"show": pid, "index": 1}] and not sync()["orders"]
    world.client.post("/studio/forget", json={"runs": [pid]})
    assert sync(second)["gone"] == [pid]
    assert world.client.post("/studio/sync", json={}, headers={"origin": "https://evil.lan"}).status_code == 403


def test_the_history_survives(world, tmp_path):
    from pixel_art.queue import Queue

    world.run("01")
    stored = json.loads((world.config.data_dir / "runs.json").read_text())
    stored[0]["status"] = "running"
    (world.config.data_dir / "runs.json").write_text(json.dumps(stored))
    again = Queue(world.config, type("Tools", (), {"tools": {"01_text": None}})(), world.comfy, None)
    assert again.get("1")["status"] == "error" and "restarted" in again.get("1")["error"]
