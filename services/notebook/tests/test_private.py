"""Pages that are kept from models. The client is one here, unless it says that a person is asking."""

import json

import pytest

SHOW = {"X-Private-Pages": "show"}
SECRET = "hunter2"


def lock(world, name, private=True):
    r = world.client.put(f"/api/pages/{name}/private", json={"private": private}, headers=SHOW)
    assert r.is_success and r.json()["private"] is private, r.text


@pytest.fixture()
def locked(world):
    world.write("Keys", f"the password is {SECRET}")
    world.write("Plan", "See [[Keys]]")
    lock(world, "Keys")
    return world


def test_only_a_person_can_change_it(world):
    for private in (True, False):
        assert world.client.put("/api/pages/Welcome/private", json={"private": private}).status_code == 403
    lock(world, "Welcome")
    assert world.client.put("/api/pages/Welcome/private", json={"private": False}).status_code == 403
    lock(world, "welcome", False)
    assert "Welcome" in world.names()


def test_a_person_sees_everything(locked):
    page = locked.client.get("/api/pages/Keys", headers=SHOW).json()
    assert SECRET in page["text"] and page["private"] and page["linked_from"] == ["Plan"]
    assert {p["name"]: p["private"] for p in locked.client.get("/api/pages", headers=SHOW).json()} == {"Keys": True, "Plan": False, "Welcome": False}
    assert [f["name"] for f in locked.client.get("/api/search", params={"q": SECRET}, headers=SHOW).json()] == ["Keys"]
    version = locked.client.get("/api/history", headers=SHOW).json()[0]["id"]
    assert locked.client.get(f"/api/history/{version}", headers=SHOW).is_success


def test_no_way_in_without_the_header(locked):
    c = locked.client
    old = c.get("/api/history", headers=SHOW).json()[0]["id"]
    asked = [c.get("/api/pages"), c.get("/api/pages/Keys"), c.get("/api/pages/KEYS"), c.get("/api/pages/Plan"), c.get("/api/search"), c.get("/api/search", params={"q": SECRET}),
             c.get("/api/history"), c.get("/api/history", params={"page": "Keys"}), c.get(f"/api/history/{old}"), c.get(f"/api/history/{old}", params={"page": "Keys"}), c.get("/api/chat"),
             c.put("/api/pages/Keys", json={"text": "x", "base": "0"}), c.post("/api/pages", json={"name": "keys", "text": "x"}), c.post("/api/pages/Keys/rename", json={"name": "Open"}),
             c.post("/api/pages/Keys/restore", json={"version": old}), c.post("/api/pages/Plan/restore", json={"version": old, "name": "Keys"}), c.delete("/api/pages/Keys"),
             c.post(f"/api/history/{old}/undo"), *(c.post("/api/write", json={"page": "[[Keys]]", "text": "x", **more}) for more in ({}, {"whole": True}, {"replace": "password"}))]
    assert not any(SECRET in r.text for r in asked)
    assert [r.status_code for r in asked[11:]] == [403] * 10 and asked[1].status_code == asked[2].status_code == asked[6].status_code == asked[8].status_code == 403
    assert asked[0].json() and "Keys" not in asked[0].text and asked[3].json()["linked_from"] == [] and "Keys" not in asked[4].text and asked[5].json() == []
    assert SECRET in c.get("/api/pages/Keys", headers=SHOW).json()["text"]


def test_the_model_here_does_not_get_it(locked):
    tools = [("read_page", {"name": "Keys"}), ("read_page", {"name": "[[keys]]"}), ("edit_page", {"name": "Keys", "changes": [{"old": "", "new": "x"}]}), ("write_page", {"name": "Keys", "text": "x"}),
             ("rename_page", {"name": "Keys", "new_name": "Open"}), ("delete_page", {"name": "Keys"}), ("list_pages", {}), ("search", {"words": SECRET})]
    locked.ask("What is in it?", tools, "I can't see it.", page="Keys", selection=f"is {SECRET}")
    sent = [r.body for r in locked.model.requests]
    assert SECRET not in json.dumps(sent)
    first = [b["text"] for b in sent[0]["messages"][0]["content"]]
    assert "- Plan" in first[0] and "- Keys" not in first[0] and any("keeps the page that is open from you" in text for text in first)
    results = sent[1]["messages"][-1]["content"]
    assert [bool(r.get("is_error")) for r in results] == [True] * 6 + [False] * 2 and "Keys" not in results[6]["content"] and "Nothing was found" in results[7]["content"]
    assert SECRET in locked.client.get("/api/pages/Keys", headers=SHOW).json()["text"]


def test_what_was_said_before_is_not_repeated(world):
    world.write("Keys", SECRET)
    world.ask("What is the password?", f"It is {SECRET}.", page="Keys")
    lock(world, "Keys")
    world.ask("And now?", "I can't see it.", page="Keys")
    assert SECRET not in json.dumps(world.model.requests[-1].body)
    assert world.client.get("/api/chat").json()["chat"] == []
    assert SECRET in world.client.get("/api/chat", headers=SHOW).text  # the user still sees it


def test_it_stays_locked_under_another_name(locked):
    c = locked.client
    assert c.post("/api/pages/Keys/rename", json={"name": "Passwords"}, headers=SHOW).json()["private"]
    assert c.get("/api/pages/Passwords").status_code == 403
    c.post("/api/pages", json={"name": "Keys", "text": "a new one"})
    assert c.get("/api/pages/Keys").is_success  # the old name is free
    c.delete("/api/pages/Keys")

    renamed = next(v for v in c.get("/api/history", headers=SHOW).json() if v["title"] == "Rename Keys to Passwords")
    assert c.post(f"/api/history/{renamed['id']}/undo", headers=SHOW).is_success
    assert c.get("/api/pages/Keys").status_code == 403

    (locked.folder / "Keys.md").rename(locked.folder / "Secrets.md")  # another program did it
    assert c.get("/api/pages/Secrets").status_code == 403 and SECRET not in c.get("/api/search", params={"q": SECRET}).text


def test_it_stays_locked_when_it_comes_back(locked):
    c = locked.client
    c.delete("/api/pages/Keys", headers=SHOW)
    assert c.post("/api/pages", json={"name": "Keys"}).status_code == 403
    deleted = c.get("/api/history", headers=SHOW).json()[0]["id"]
    assert c.post(f"/api/history/{deleted}/undo", headers=SHOW).is_success
    assert c.get("/api/pages/Keys").status_code == 403 and c.get("/api/pages/Keys", headers=SHOW).is_success


def test_links_in_it_follow(locked):
    world = locked
    world.client.put("/api/pages/Keys", json={"text": "[[Plan]]", "base": world.client.get("/api/pages/Keys", headers=SHOW).json()["version"]}, headers=SHOW)
    world.ask("Rename it", [("rename_page", {"name": "Plan", "new_name": "Plans"})], "Done.", page="Plan")
    assert "Keys" not in world.model.requests[-1].body["messages"][-1]["content"][0]["content"]
    assert world.client.get("/api/pages/Keys", headers=SHOW).json()["text"] == "[[Plans]]"
