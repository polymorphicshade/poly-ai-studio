import os
import sys

import pytest
from fastapi.testclient import TestClient

from reverse_studio import files


def create(world, **options):
    response = world.client.post("/api/projects", json={"name": "My Program"} | options)
    assert response.status_code == 201, response.text
    return response.json()


def give(world, *named, project="my-program"):
    return world.client.post(f"/api/projects/{project}/targets", files=[("files", n) for n in named])


def test_a_project_from_start_to_end(world):
    made = create(world, question="What does it send?", agent={"cli": "claude", "provider": "local", "work": "elsewhere", "game": "x"}, start=False)
    assert made["id"] == "my-program" and made["agent"] == "i1" and made["error"] is None and made["targets"] == []
    asked = world.code.instances["i1"]
    assert asked["reverse"] == "my-program" and asked["start"] is False and "What does it send?" in asked["prompt"] and not {"work", "game"} & set(asked)
    assert asked["home"] == "reverse" and asked["offline"] is True
    work = world.folder / "my-program" / "work"
    assert (work / "AGENTS.md").read_text("utf-8").startswith("# My Program\n") and (work / "CLAUDE.md").read_text() == "@AGENTS.md\n"
    assert (world.folder / "my-program" / "analysis").is_dir()

    assert world.client.patch("/api/projects/my-program", json={"name": "Other"}).json()["name"] == "Other"
    assert [(p["id"], p["name"]) for p in TestClient(world.make()).get("/api/projects").json()] == [("my-program", "Other")]  # also after a restart
    assert world.client.delete("/api/projects/my-program").status_code == 204
    assert not world.code.instances and not (world.folder / "my-program").exists() and world.client.get("/api/projects/my-program").status_code == 404
    assert create(world)["id"] == "my-program-2"  # otherwise its agent would go on with the old conversation
    assert world.client.post("/api/projects", json={"name": " "}).status_code == 422


def test_agents(world):
    world.code.refuse = "Choose one of OpenRouter's models"
    refused = create(world, agent={"provider": "openrouter"})
    assert refused["error"] == "Choose one of OpenRouter's models" and refused["agent"] is None  # but the project is there
    world.code.refuse = None
    url = "/api/projects/my-program/agent"
    for agent, offline in (({"cli": "opencode"}, True), ({"provider": "own"}, False), ({"cli": "shell", "provider": "own"}, True), ({"offline": False}, False)):
        now = world.client.post(url, json=agent).json()["agent"]
        assert list(world.code.instances) == [now] and world.code.instances[now]["offline"] is offline, agent
        assert world.code.instances[now]["prompt"] == ""  # nobody asked anything


def test_the_files_to_look_into(world):
    create(world)
    given = give(world, ("../My app (1).exe", b"MZ"), ("lib.dll", b"one"), ("lib.dll", b"two"))
    assert given.status_code == 201 and given.json()["added"] == ["My-app-(1).exe", "lib.dll", "lib-2.dll"]
    assert [(f["path"], f["size"]) for f in given.json()["targets"]] == [("My-app-(1).exe", 2), ("lib-2.dll", 3), ("lib.dll", 3)]
    folder = world.folder / "my-program" / "targets"
    (folder / "sub").mkdir()
    (folder / "sub" / "data.bin").write_bytes(b"x")  # somebody put it there on the server
    url = "/api/projects/my-program"
    assert "sub/data.bin" in [f["path"] for f in world.client.get(url).json()["targets"]]
    assert world.client.delete(f"{url}/targets/sub/data.bin").status_code == 204 and not (folder / "sub").exists() and (folder / "lib.dll").exists()
    for bad in ("nothing", "..%2fproject.json", "sub"):
        assert world.client.delete(f"{url}/targets/{bad}").status_code == 404, bad
    assert give(world, ("a", b"x"), project="other").status_code == 404


def test_files_that_are_too_large(world, monkeypatch):
    create(world)
    monkeypatch.setattr(files, "MAX_FILE", 3)
    refused = give(world, ("a", b"xxx"), ("b", b"xxxx"))
    assert refused.status_code == 413 and "b is too large" in refused.json()["detail"]
    assert not list((world.folder / "my-program" / "targets").iterdir())  # all or nothing


def test_what_the_agent_makes(world):
    create(world)
    url, work = "/api/projects/my-program", world.folder / "my-program" / "work"
    assert world.client.get(f"{url}/findings").json() == {"text": ""}
    (work / "findings.md").write_text("# It says hello", "utf-8")
    (work / "out").mkdir()
    (work / "out" / "a b.html").write_text("<script>alert(1)</script>")
    (work / "node_modules").mkdir()
    (work / "node_modules" / "x.js").write_text("x")
    assert world.client.get(f"{url}/findings").json() == {"text": "# It says hello"}
    assert [f["path"] for f in world.client.get(url).json()["files"]] == ["AGENTS.md", "CLAUDE.md", "findings.md", "out/a b.html"]
    page = world.client.get(f"{url}/files/out/a%20b.html")
    assert page.text == "<script>alert(1)</script>" and page.headers["content-type"] == "application/octet-stream"
    assert page.headers["content-disposition"] == "attachment; filename*=UTF-8''a%20b.html" and page.headers["x-content-type-options"] == "nosniff"
    for bad in ("nothing", "out", "..%2fproject.json", "%2fetc%2fpasswd"):
        assert world.client.get(f"{url}/files/{bad}").status_code == 404, bad


@pytest.mark.skipif(sys.platform == "win32", reason="links and pipes need rights there")
def test_nothing_leads_out_of_the_folder(world):
    create(world)
    create(world, name="Secret")
    secret, work = world.folder / "secret", world.folder / "my-program" / "work"
    (secret / "work" / "findings.md").write_text("secret")
    (work / "findings.md").symlink_to(secret / "work" / "findings.md")
    (work / "out").symlink_to(secret / "work")
    os.mkfifo(work / "pipe")
    url = "/api/projects/my-program"
    assert world.client.get(f"{url}/findings").json() == {"text": ""}
    assert [f["path"] for f in world.client.get(url).json()["files"]] == ["AGENTS.md", "CLAUDE.md"]
    for path in ("findings.md", "out/findings.md", "pipe"):
        assert world.client.get(f"{url}/files/{path}").status_code == 404, path
    (work / "locked" / "inner").mkdir(parents=True)
    (work / "locked").chmod(0)
    assert world.client.delete(url).status_code == 204 and not (world.folder / "my-program").exists()
    assert (secret / "work" / "findings.md").read_text() == "secret"
