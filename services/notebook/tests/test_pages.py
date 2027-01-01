import subprocess

import pytest

from notebook.app import create_app
from notebook.config import Settings


def git(world, *command):
    return subprocess.run(["git", "-c", "safe.directory=*", *command], cwd=world.folder, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def test_it_begins_with_a_page(world):
    assert world.names() == ["Welcome"] and [h["title"] for h in world.history()] == ["Begin the notebook"]


def test_writing(world):
    page = world.write("Plan", "one")
    assert (world.folder / "Plan.md").read_text("utf-8") == "one"
    newer = world.client.put("/api/pages/plan", json={"text": "two", "base": page["version"]}).json()
    assert newer["name"] == "Plan" and newer["version"] != page["version"]
    r = world.client.put("/api/pages/Plan", json={"text": "three", "base": page["version"]})
    assert r.status_code == 409 and world.text("Plan") == "two"
    assert world.client.put("/api/pages/Plan", json={"text": "two", "base": page["version"]}).json()["version"] == newer["version"]  # the same thing twice
    assert world.client.put("/api/pages/Nothing", json={"text": "a", "base": "0"}).status_code == 404 and world.client.post("/api/pages", json={"name": "PLAN"}).status_code == 409


@pytest.mark.parametrize("name", ["", " ", "a/b", "..", ".hidden", "a|b", "x" * 101, "CON", "a[1]", "a#b", "end."])
def test_names_that_no_file_can_have(world, name):
    assert world.client.post("/api/pages", json={"name": name}).status_code == 422


def test_what_was_written_becomes_one_version(world):
    world.write("Plan", "one")
    world.write("Plan", "one\ntwo")
    first, _ = world.history()
    assert first["title"] == "Add Plan" and first["pages"] == [{"name": "Plan", "change": "added"}] and first["model"] is None
    world.write("Plan", "one\ntwo\nthree")
    [edit, _] = world.history(page="Plan")
    found = world.client.get(f"/api/history/{edit['id']}", params={"page": "Plan"}).json()
    assert edit["title"] == "Edit Plan" and "+three" in found["diff"] and found["text"] == "one\ntwo\nthree"
    assert world.client.get("/api/history/--all").status_code == 404 and world.client.get("/api/history/abcdef1").status_code == 404


def test_other_programs_can_change_the_pages(world):
    (world.folder / "From outside.md").write_bytes("Grüße\r\n[[Welcome]]".encode("cp1252"))
    (world.folder / "notes.txt").write_text("not a page")
    assert "From outside" in world.names() and "notes" not in world.names() and world.text("From outside") == "Grüße\n[[Welcome]]"
    assert world.client.get("/api/pages/Welcome").json()["linked_from"] == ["From outside"]
    assert {p["name"] for p in world.history()[0]["pages"]} == {"From outside", "notes.txt"} and not git(world, "status", "--porcelain")


def test_renaming(world):
    world.write("Ideas", "[[Ideas]]")
    world.write("Plan", "See [[ideas|these]]")
    page = world.client.post("/api/pages/Ideas/rename", json={"name": "Good ideas"}).json()
    assert page["name"] == "Good ideas" and page["text"] == "[[Good ideas]]" and world.text("Plan") == "See [[Good ideas|these]]" and page["linked_from"] == ["Plan"]
    assert world.history()[0]["title"] == "Rename Ideas to Good ideas" and "Ideas" not in world.names()
    assert world.client.post("/api/pages/Plan/rename", json={"name": "good ideas"}).status_code == 409
    assert world.client.post("/api/pages/Plan/rename", json={"name": "PLAN"}).json()["name"] == "PLAN"


def test_history_follows_a_page_to_its_new_name(world):
    text = "\n".join(f"line {i}" for i in range(30))
    world.write("Old", text)
    world.history()
    world.write("Old", text + "\nmore")
    world.client.post("/api/pages/Old/rename", json={"name": "New"})
    versions = world.history(page="New")
    assert [v["title"] for v in versions] == ["Rename Old to New", "Edit Old", "Add Old"] and versions[-1]["pages"][0]["name"] == "Old"
    page = world.client.post("/api/pages/New/restore", json={"version": versions[-1]["id"], "name": "Old"}).json()
    assert page["name"] == "New" and page["text"] == text and "Old" not in world.names()


def test_deleting_and_getting_it_back(world):
    world.write("Plan", "one")
    assert world.client.delete("/api/pages/Plan").status_code == 204 and world.client.get("/api/pages/Plan").status_code == 404
    version = world.history()[0]
    assert version["title"] == "Delete Plan" and world.client.post(f"/api/history/{version['id']}/undo").json()["title"] == "Undo: Delete Plan"
    assert world.text("Plan") == "one"


def test_taking_back_only_one_change(world):
    lines = [f"line {i}" for i in range(20)]
    world.write("Plan", "\n".join(lines))
    world.history()
    world.write("Plan", "\n".join(["first", *lines[1:]]))
    change = world.history()[0]
    world.write("Plan", "\n".join(["first", *lines[1:-1], "last"]))
    assert world.client.post(f"/api/history/{change['id']}/undo").is_success and world.text("Plan") == "\n".join([*lines[:-1], "last"])
    assert world.client.post(f"/api/history/{change['id']}/undo").status_code == 409
    world.write("Plan", "all new")
    assert world.client.post(f"/api/history/{change['id']}/undo").status_code == 409 and world.text("Plan") == "all new" and not git(world, "status", "--porcelain")


def test_search(world):
    world.write("Garden", "Plant the tomatoes\nWater them")
    world.write("Tomatoes", "Red")
    found = world.client.get("/api/search", params={"q": "TOMATOES"}).json()
    assert [f["name"] for f in found] == ["Tomatoes", "Garden"] and found[1]["lines"] == [{"line": 1, "text": "Plant the tomatoes"}]
    assert not world.client.get("/api/search", params={"q": " "}).json()


def test_the_beginning_stays(world):
    assert world.client.post(f"/api/history/{world.history()[-1]['id']}/undo").status_code == 409 and world.names() == ["Welcome"]


def test_the_end_makes_a_version_of_what_is_left(world, tmp_path):
    from fastapi.testclient import TestClient

    folder = tmp_path / "other"
    with TestClient(create_app(Settings(data_dir=folder))) as client:
        client.post("/api/pages", json={"name": "Plan", "text": "one"})
    out = subprocess.run(["git", "-c", "safe.directory=*", "log", "--format=%s"], cwd=folder / "pages", capture_output=True, text=True, check=True).stdout
    assert out.split("\n")[0] == "Add Plan"


def test_what_a_chat_writes(world):
    """POST /api/write is for models that don't know a page's version."""
    def write(page, text, status=200, **more):
        r = world.client.post("/api/write", json={"page": page, "text": text, **more})
        assert r.status_code == status, r.text
        return r.json()

    made = write("[[Shopping]]", "- milk")
    assert made["name"] == "Shopping" and world.text("Shopping") == "- milk\n"
    newest = world.history()[0]
    assert newest["id"] == made["version"] and newest["title"] == "Add Shopping" and newest["model"] == "Chat"
    world.write("Shopping", "- milk\n- eggs")  # a person's change is a version of its own
    write("shopping.md", "## Sunday\n- flour")
    assert world.text("Shopping") == "- milk\n- eggs\n\n## Sunday\n- flour\n" and [v["model"] for v in world.history()[:2]] == ["Chat", None]
    write("Shopping", "- six eggs", replace="- eggs")
    assert "- six eggs" in world.text("Shopping") and "- milk" in world.text("Shopping")
    for replace, why in (("- tea", "isn't in the page"), ("- ", "times")):
        assert why in write("Shopping", "x", 422, replace=replace)["detail"]
    write("Nothing", "x", 404, replace="y")
    write("a/b", "x", 422)
    write("Shopping", "nothing", whole=True)
    assert world.text("Shopping") == "nothing\n"
    world.client.post(f"/api/history/{world.history()[0]['id']}/undo")
    assert "- six eggs" in world.text("Shopping")


def test_all_pages_without_words(world):
    world.write("Plan", "one")
    assert [p["name"] for p in world.client.get("/api/search").json()] == ["Plan", "Welcome"]
