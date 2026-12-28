"""The model files in the file manager."""

import io
import json
import os
import time
import zipfile

import pytest
from fastapi.testclient import TestClient

HUB = "wan/huggingface/hub"
BASE, GGUF = f"{HUB}/models--Wan-AI--Animate", f"{HUB}/models--Quant--Animate-GGUF"
FOLDER = "ace-step/ace-step/checkpoints/vae"
LAYOUT = {
    f"{FOLDER}/config.json": b'{"_class_name": "Vae"}', f"{FOLDER}/model.safetensors": b"v" * 50,
    "ace-step/ace-step/checkpoints/config.json": b'{"model_type": "x"}',  # there is no model beside it, only folders with some
    "qwen-chat/hub/me--Chat/chat-Q4.gguf": b"c" * 70, "qwen-chat/hub/me--Chat/chat-Q8.gguf.part": b"c" * 5, "qwen-chat/hub/me--Chat/.files.json": b"{}",
    "stable-diffusion/Stable-diffusion/Put checkpoints here.txt": b"",
    "stable-diffusion/Stable-diffusion/fox.safetensors": b"f" * 90, "stable-diffusion/Stable-diffusion/fox.preview.png": b"p", "stable-diffusion/Stable-diffusion/fox.v2.ckpt": b"g" * 80,
    "stable-diffusion/Stable-diffusion/fox.v2.json": b"{}",
    "framepack/triton/kernel.bin": b"x", "wan-loras/walk.safetensors": b"w" * 10,
    "my-chat-models/big-00001-of-00002.gguf": b"1" * 20, "my-chat-models/big-00002-of-00002.gguf": b"2" * 20,
    "something-else/private.safetensors": b"x",
}


def age(root):
    for file in root.rglob("*"):
        if file.is_file() and not file.is_symlink():
            os.utime(file, (1000, 1000))


def cached(root, repo, revision, files):
    """As huggingface_hub stores it: {name: content}, with the content under its hash."""
    for name, content in files.items():
        blob = root / repo / "blobs" / f"hash-{content[:2].decode()}"
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(content)
        link = root / repo / "snapshots" / revision / name
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(os.path.relpath(blob, link.parent))
        except OSError:
            pytest.skip("Windows only lets developers make links")


@pytest.fixture()
def root(tmp_path):
    root = tmp_path / "models"
    for name, content in LAYOUT.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(content)
    (tmp_path / "secret.safetensors").write_bytes(b"secret")
    age(root)
    return root


@pytest.fixture()
def client(make_world, root):
    world = make_world(models_dir=root)
    with TestClient(world.app) as client:
        client.world = world
        yield client


def listed(client, **params):
    r = client.get("/api/models", params=params)
    assert r.status_code == 200, r.text
    return {m["path"]: m for m in r.json()["models"]}


def delete(client, *paths):
    r = client.post("/api/models/delete", json={"paths": list(paths)})
    assert r.status_code == 200, r.text
    return r.json()


def test_the_list(client):
    body = client.get("/api/models").json()
    found = {m["path"]: m for m in body["models"]}
    assert set(found) == {
        FOLDER, "qwen-chat/hub/me--Chat/chat-Q4.gguf", "qwen-chat/hub/me--Chat/chat-Q8.gguf.part", "stable-diffusion/Stable-diffusion/fox.safetensors",
        "stable-diffusion/Stable-diffusion/fox.v2.ckpt", "wan-loras/walk.safetensors", "my-chat-models/big.gguf"}
    assert (found[FOLDER]["kind"], found[FOLDER]["size"], found[FOLDER]["count"]) == ("folder", 72, 2)
    fox = found["stable-diffusion/Stable-diffusion/fox.safetensors"]
    assert (fox["size"], fox["own"], fox["service"], fox["source"]) == (91, True, "stable-diffusion", "Stable-diffusion")
    big = found["my-chat-models/big.gguf"]
    assert (big["size"], big["count"], big["service"], big["own"]) == (40, 2, "qwen-chat", True)
    assert found["qwen-chat/hub/me--Chat/chat-Q8.gguf.part"]["kind"] == "unfinished" and not found["qwen-chat/hub/me--Chat/chat-Q4.gguf"]["own"]
    assert body["total"] == 7 and body["size"] == sum(m["size"] for m in found.values()) and body["disk"]["free"] > 0
    rows = {s["id"]: s for s in body["services"]}
    assert rows["qwen-chat"]["models"] == 3 and rows["talk"]["models"] == 0 and "code" not in rows
    assert {p["folder"]: p["service"] for p in body["places"]}["wan-loras"] == "wan"


def test_filters_and_order(client):
    assert list(listed(client, service="wan")) == ["wan-loras/walk.safetensors"]
    assert list(listed(client, search="FOX v2")) == ["stable-diffusion/Stable-diffusion/fox.v2.ckpt"]
    sizes = [m["size"] for m in listed(client).values()]
    assert sizes == sorted(sizes, reverse=True)
    assert client.get("/api/models?service=nope").status_code == 404


def test_deleting(client, root):
    body = delete(client, "stable-diffusion/Stable-diffusion/fox.safetensors", "my-chat-models/big.gguf", FOLDER, "wan-loras/nope.safetensors")
    assert (body["deleted"], body["freed"], body["failed"]) == (3, 91 + 40 + 72, {"wan-loras/nope.safetensors": "It isn't there"})
    # What belongs to another model stays, and so do the folders for your own.
    assert {p.name for p in (root / "stable-diffusion/Stable-diffusion").iterdir()} == {"Put checkpoints here.txt", "fox.v2.ckpt", "fox.v2.json"}
    assert not any((root / "my-chat-models").iterdir()) and not (root / FOLDER).exists() and (root / FOLDER).parent.is_dir()
    # They were unloaded first, and nobody else.
    assert sorted(client.world.log) == ["unload ace-step", "unload qwen-chat", "unload stable-diffusion"]


@pytest.mark.parametrize("path", ["../secret.safetensors", "wan-loras/../../secret.safetensors", "wan-loras", "", "something-else/private.safetensors", "framepack/triton/kernel.bin"])
def test_only_models_can_be_deleted_and_read(client, root, path):
    before = sorted(root.parent.rglob("*"))
    assert delete(client, path)["deleted"] == 0 and sorted(root.parent.rglob("*")) == before
    assert client.get(f"/api/models/files/{path.replace('..', '%2e%2e')}").status_code == 404


def test_a_working_service_keeps_its_models(client, root):
    client.world.fakes["wan"].busy = True
    client.world.stop("qwen-chat")
    body = delete(client, "wan-loras/walk.safetensors", "qwen-chat/hub/me--Chat/chat-Q4.gguf")
    assert body["deleted"] == 1 and "Wan is working" in body["failed"]["wan-loras/walk.safetensors"] and (root / "wan-loras/walk.safetensors").is_file()


def test_a_running_download_stays(client, root):
    part = root / "qwen-chat/hub/me--Chat/chat-Q8.gguf.part"
    os.utime(part, (time.time(), time.time()))
    path = part.relative_to(root).as_posix()
    assert delete(client, path)["failed"] == {path: "It is being downloaded"} and part.is_file()
    os.utime(part, (1000, 1000))
    assert delete(client, path)["deleted"] == 1 and not part.exists()


def test_the_cache_of_hugging_face(client, root):
    cached(root, BASE, "rev1", {"config.json": b"{} base", "vae/model.safetensors": b"vae" * 20})
    cached(root, GGUF, "rev1", {"q4.gguf": b"q4." * 10, "q8.gguf": b"q8." * 30, "README.md": b"old"})
    cached(root, GGUF, "rev2", {"q4.gguf": b"q4." * 10, "README.md": b"new"})
    (root / GGUF / "blobs/hash-q5.incomplete").write_bytes(b"q5")
    age(root)
    found = listed(client, service="wan")
    base, q4, q8, rest = found[BASE], found[f"{GGUF}/q4.gguf"], found[f"{GGUF}/q8.gguf"], found[GGUF]
    assert (base["name"], base["kind"], base["size"], base["own"]) == ("Wan-AI/Animate", "repository", 67, False)
    # Two revisions share a file: it takes its space once.
    assert (q4["name"], q4["source"], q4["size"], q8["size"], rest["size"]) == ("q4.gguf", "Quant/Animate-GGUF", 30, 90, 3 + 3 + 2)

    assert client.get(f"/api/models/files/{GGUF}/q8.gguf").content == b"q8." * 30
    assert delete(client, f"{GGUF}/q4.gguf")["freed"] == 30
    assert not (root / GGUF / "blobs/hash-q4").exists() and (root / GGUF / "snapshots/rev1/q8.gguf").read_bytes() == b"q8." * 30
    assert not list((root / GGUF).rglob("q4.gguf"))
    # The rest goes without the model, and the folder with the last of it.
    assert delete(client, GGUF)["deleted"] == 1
    assert [p.name for p in (root / GGUF / "blobs").iterdir()] == ["hash-q8"]
    assert delete(client, f"{GGUF}/q8.gguf", BASE)["deleted"] == 2
    assert not (root / GGUF).exists() and not (root / BASE).exists() and (root / HUB).is_dir()


def test_a_shared_file_stays_while_it_is_needed(client, root):
    cached(root, GGUF, "rev1", {"a.gguf": b"abc", "copy.gguf": b"abc"})
    age(root)
    delete(client, f"{GGUF}/a.gguf")
    assert (root / GGUF / "snapshots/rev1/copy.gguf").read_bytes() == b"abc"


def test_a_link_goes_without_what_it_leads_to(client, root):
    outside = root.parent / "secret.safetensors"
    try:
        (root / "wan-loras/link.safetensors").symlink_to(outside)
    except OSError:
        pytest.skip("Windows only lets developers make links")
    assert delete(client, "wan-loras/link.safetensors")["deleted"] == 1 and outside.is_file()


def test_downloading(client):
    r = client.get("/api/models/files/wan-loras/walk.safetensors")
    assert r.content == b"w" * 10 and 'filename="walk.safetensors"' in r.headers["content-disposition"] and r.headers["content-type"] == "application/octet-stream"
    r = client.get(f"/api/models/files/{FOLDER}")
    assert 'filename="vae.zip"' in r.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        assert sorted(archive.namelist()) == [f"{FOLDER}/config.json", f"{FOLDER}/model.safetensors"]
        assert json.loads(archive.read(f"{FOLDER}/config.json")) == {"_class_name": "Vae"}
    assert client.get("/api/models/files/qwen-chat/hub/me--Chat/chat-Q8.gguf.part").status_code == 404


def test_adding(client, root):
    r = client.put("/api/models/files/stable-diffusion/Lora/new one.safetensors", content=b"n" * 9_000_000)  # the folder isn't there yet
    assert r.status_code == 201 and r.json()["size"] == 9_000_000
    assert [p.name for p in (root / "stable-diffusion/Lora").iterdir()] == ["new one.safetensors"]
    assert listed(client)["stable-diffusion/Lora/new one.safetensors"]["own"]
    r = client.put("/api/models/files/wan-loras/walk.safetensors", content=b"other")
    assert r.status_code == 409 and (root / "wan-loras/walk.safetensors").read_bytes() == b"w" * 10
    assert client.put("/api/models/files/wan-loras/empty.safetensors", content=b"").status_code == 422
    assert client.put("/api/models/files/wan-loras/huge.safetensors", content=b"x", headers={"Content-Length": str(10**18)}).status_code == 507
    assert [p.name for p in (root / "wan-loras").iterdir()] == ["walk.safetensors"]


@pytest.mark.parametrize("path", ["wan-loras/run.sh", "wan-loras/.hidden.safetensors", "wan-loras/%2e%2e/x.safetensors", "wan-loras/a%5Cb.safetensors", "wan/x.safetensors",
                                  "%2e%2e/x.safetensors", "wan-loras/", "x.safetensors", "wan-loras/deeper/x.safetensors"])
def test_only_models_can_be_added_and_only_where_they_belong(client, root, path):
    before = sorted(root.parent.rglob("*"))
    assert client.put(f"/api/models/files/{path}", content=b"x").status_code == 422
    assert sorted(root.parent.rglob("*")) == before


def test_other_websites_and_strangers_are_refused(make_world, root):
    with TestClient(make_world(models_dir=root, password="me:secret").app) as client:
        assert client.get("/api/models").status_code == 401 and client.put("/api/models/files/wan-loras/x.safetensors", content=b"x").status_code == 401
        r = client.post("/api/models/delete", json={"paths": ["wan-loras/walk.safetensors"]}, auth=("me", "secret"), headers={"Sec-Fetch-Site": "cross-site"})
        assert r.status_code == 403 and (root / "wan-loras/walk.safetensors").is_file()


def test_without_any(make_world, tmp_path):
    with TestClient(make_world(models_dir=tmp_path / "nothing").app) as client:
        body = client.get("/api/models").json()
        assert body["models"] == [] and body["disk"]["total"] > 0
