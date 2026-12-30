import io

from PIL import Image

PHONE = {"id": "login", "type": "frame", "x": 0, "y": 0, "width": 390, "height": 844, "text": "Login"}
BUTTON = {"id": "ok", "type": "rectangle", "x": 40, "y": 700, "width": 310, "height": 56, "text": "Sign in", "frame": "login"}


def edit(**given):
    return [("edit_drawing", {"title": "Draw", **given})]


def test_drawing_something(world):
    drawing = world.create()
    got = world.ask(drawing, "A login screen", edit(title="Draw the login screen", put=[PHONE, BUTTON]), [("look", {})], "There is a login screen.")
    asked, answer = got["chat"]
    assert answer["text"] == "There is a login screen." and [s["kind"] for s in answer["steps"]] == ["do", "look"] and answer["drawings"] == [{"id": drawing, "name": "App"}]
    picture = world.client.get(f"/api/drawings/{drawing}/images/{answer['steps'][1]['image']}")
    assert Image.open(io.BytesIO(picture.content)).format == "JPEG"
    there = world.there(drawing)
    assert there["ok"]["frameId"] == "login" and any(e.get("containerId") == "ok" and e["text"] == "Sign in" for e in there.values())
    first, *_, last = [r.body for r in world.model.requests]
    assert "It is empty." in first["messages"][0]["content"][0]["text"] and last["messages"][-1]["content"][0]["content"][0]["type"] == "image"

    # the next request begins with what is there, and a picture of it
    world.ask(drawing, "Make it green", edit(put=[{"id": "ok", "fill": "#b2f2bb"}]), "Done.")
    known = world.model.requests[3].body["messages"][0]["content"]
    assert '"text": "Sign in"' in known[1]["text"] and any(b["type"] == "image" for b in known) and world.there(drawing)["ok"]["backgroundColor"] == "#b2f2bb"


def test_taking_it_back(world):
    drawing = world.create()
    world.ask(drawing, "A login screen", edit(put=[PHONE, BUTTON]), "Done.")
    got = world.ask(drawing, "No button", edit(delete=["ok"]), [("create_drawing", {"name": "Other"})], "Done.")
    undo = got["chat"][-1]["undo"]
    assert "ok" not in world.there(drawing) and len(world.client.get("/api/drawings").json()) == 2
    got = world.client.post(f"/api/drawings/{drawing}/undo/{undo}").json()
    assert "ok" in world.there(drawing) and [d["id"] for d in world.client.get("/api/drawings").json()] == [drawing]
    assert got["chat"][-1]["note"] and got["chat"][-2]["undone"] and got["chat"][-2]["undo"] is None
    assert world.client.post(f"/api/drawings/{drawing}/undo/{undo}").status_code == 404


def test_somebody_draws_at_the_same_time(world):
    drawing = world.create()
    world.dash.meanwhile = lambda d: d["elements"].append({"id": "mine", "type": "ellipse", "x": 900, "y": 0, "width": 50, "height": 50, "version": 1})
    world.ask(drawing, "A login screen", edit(put=[PHONE, BUTTON]), "Done.")
    assert {"mine", "login", "ok"} <= world.there(drawing).keys()


def test_what_goes_wrong_is_told_to_the_model(world):
    drawing = world.create()
    got = world.ask(drawing, "Something", edit(put=[{"id": "a", "type": "star"}, PHONE]), edit(delete=["nothing"]), [("dance", {})], [("read_drawing", {"drawing": "none"})], "Sorry.")
    results = [r.body["messages"][-1]["content"][0] for r in world.model.requests[1:]]
    assert "except for" in results[0]["content"] and "type of a new element" in results[0]["content"] and "login" in world.there(drawing)
    assert all(r["is_error"] for r in results[1:]) and [s["ok"] for s in got["chat"][1]["steps"]] == [False, False]


def test_the_token_is_renewed(world):
    drawing = world.create()
    world.dash.token = "two"
    assert world.client.patch(f"/api/drawings/{drawing}", json={"name": "New"}).json()["name"] == "New"


def test_a_model_that_sees_nothing(world):
    drawing = world.create(sees=False)
    world.ask(drawing, "A login screen", edit(put=[PHONE, BUTTON]), "Done.")
    assert "look" not in [t["name"] for t in world.model.requests[0].body["tools"]]
    out = io.BytesIO()
    Image.new("RGB", (9, 9)).save(out, "PNG")
    r = world.client.post(f"/api/drawings/{drawing}/run", data={"prompt": "Like this"}, files=[("files", ("a.png", out.getvalue()))])
    assert r.status_code == 422 and "can't see pictures" in r.json()["detail"]
    got = world.ask(drawing, "Like this", "Fine.", files=[("list.txt", b"Name, password")])
    assert got["chat"][-2]["files"] == ["list.txt"] and any("Name, password" in b.get("text", "") for b in world.model.requests[-1].body["messages"][0]["content"])


def test_settings_and_the_end(world):
    drawing = world.create()
    path = f"/api/drawings/{drawing}"
    assert world.client.patch(path, json={"settings": {"provider": "openrouter"}}).status_code == 422
    assert world.client.patch(path, json={"settings": {"provider": "anthropic", "effort": "high"}}).json()["settings"]["effort"] == "high"
    assert world.client.post(f"{path}/run", data={"prompt": " "}).status_code == 422 and world.client.delete(f"{path}/chat").json()["chat"] == []
    assert world.client.delete(path).status_code == 204 and world.dash.drawings[drawing]["collectionId"] == "trash" and world.client.get("/api/drawings").json() == []
    assert world.client.get("/api/drawings/none").status_code == 404
    world.dash.running = False
    r = world.client.get("/api/drawings")
    assert r.status_code == 503 and "not running" in r.json()["detail"] and world.client.get("/api/health").json()["ok"]
