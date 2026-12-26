"""Jobs: work that goes on without a client, and can be watched and cancelled."""

import asyncio
import json
import time

import pytest
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from fastapi.testclient import TestClient

from gateway import jobs as jobs_module
from gateway.services import Rule, load_services


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(jobs_module, "POLL", 0.01)


def until(check, seconds=5.0):
    end = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < end, "this never happened"
        time.sleep(0.01)
    return found


def slow_audio(world, service="chatterbox"):
    """A stand-in that works until it is let go or told to stop."""
    fake = world.fakes[service]
    fake.going, fake.go, fake.seen = {}, False, []

    @fake.api.post("/api/tts/slow")
    async def slow(request: Request):
        job = request.headers.get("x-job-id")
        fake.seen.append((await request.body()).decode())
        fake.going[job] = "running"
        while not fake.go:
            if fake.going[job] == "cancelled":
                raise HTTPException(499, "Cancelled")
            await asyncio.sleep(0.005)
        fake.going.pop(job)
        return Response(b"RIFFsound", media_type="audio/wav", headers={"X-TTS-Metadata": "%7B%22seed%22%3A7%7D"})

    @fake.api.get("/api/progress/{job}")
    async def progress(job: str):
        if job not in fake.going:
            raise HTTPException(404)
        return {"step": 3, "total": 10, "message": "Speaking"}

    @fake.api.delete("/api/progress/{job}")
    async def stop(job: str):
        fake.going[job] = "cancelled"
        return {}
    return fake


def picture_queue(world, service="qwen-image"):
    """A stand-in with a queue of its own."""
    fake = world.fakes[service]
    fake.works = {}

    @fake.api.post("/api/generate")
    async def generate(request: Request):
        many = int(request.query_params.get("many", 1))
        new = [{"id": f"w{len(fake.works) + i}", "status": "queued", "progress": {"step": 0, "total": 4}, "message": "", "images": [], "error": None} for i in range(many)]
        fake.works |= {w["id"]: w for w in new}
        return {"jobs": new} if many > 1 else new[0]

    @fake.api.get("/api/jobs/{work}")
    async def one(work: str):
        if work not in fake.works:
            raise HTTPException(404)
        return fake.works[work]

    @fake.api.delete("/api/jobs/{work}")
    async def stop(work: str):
        fake.works[work]["status"] = "cancelled"
        return {}
    return fake


def get(client, job):
    return client.get(f"/api/jobs/{job['id']}").json()


def in_state(client, job, status):
    return until(lambda: (found := get(client, job))["status"] == status and found)


def test_a_job_answers_at_once_and_keeps_what_the_service_answered(client, world):
    r = client.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hello"}, headers={"X-Job-Label": "Gr%C3%BC%C3%9Fe", "X-Job-Text": "Hello", "X-Job-Tag": "me"})
    assert r.status_code == 202
    assert (r.json()["label"], r.json()["text"], r.json()["tag"], r.json()["path"]) == ("Grüße", "Hello", "me", "/api/chatterbox/tts/turbo")
    job = client.get(f"/api/jobs/{r.json()['id']}?wait=true").json()
    assert job["status"] == "done" and job["result"]["meta"] == {"text": "hi"} and job["result"]["type"] == "audio/wav"
    assert job["outputs"] == [job["result"]["url"]]
    r = client.get(job["result"]["url"], headers={"Range": "bytes=0-1"})
    assert (r.status_code, r.content) == (206, b"RI")
    r = client.get(job["result"]["url"] + "?download=true")
    assert r.content == b"RIFF" and r.headers["content-disposition"].startswith("attachment") and ".wav" in r.headers["content-disposition"]
    assert not (world.app.state.jobs.folder / job["id"] / "request").exists()


def test_one_after_the_other_with_progress(client, world):
    fake = slow_audio(world)
    first, second, third = (client.post("/api/jobs/chatterbox/tts/slow", content=text).json() for text in ("one", "two", "three"))
    running = until(lambda: (j := get(client, first))["progress"]["step"] and j)
    assert (running["status"], running["progress"], running["message"]) == ("running", {"step": 3, "total": 10}, "Speaking")
    assert [get(client, j)["position"] for j in (second, third)] == [1, 2]
    assert fake.seen == ["one"] and client.get("/api/status").json()["jobs"] == {"active": 3}
    assert client.get(f"/api/jobs/{first['id']}/result").status_code == 409
    fake.go = True
    in_state(client, third, "done")
    assert fake.seen == ["one", "two", "three"]
    assert get(client, first)["result"]["meta"] == {"seed": 7}


def test_cancel_one_that_runs_and_one_that_waits(client, world):
    fake = slow_audio(world)
    first, second, third = (client.post("/api/jobs/chatterbox/tts/slow", content=text).json() for text in ("one", "two", "three"))
    in_state(client, first, "running")
    assert client.post(f"/api/jobs/{second['id']}/cancel").json()["status"] == "cancelled"
    assert client.post(f"/api/jobs/{first['id']}/cancel").json()["status"] == "cancelled"
    assert fake.going[first["id"]] == "cancelled" or first["id"] not in fake.going
    in_state(client, third, "running")
    assert fake.seen == ["one", "three"]
    assert client.get(f"/api/jobs/{first['id']}/result").status_code == 410
    assert client.delete(f"/api/jobs/{third['id']}").status_code == 204  # stops it too
    until(lambda: client.get(f"/api/jobs/{third['id']}").status_code == 404)
    until(lambda: fake.going.get(third["id"]) == "cancelled")


def test_waits_for_the_gpu_and_says_for_whom(client, world):
    fake, _ = slow_audio(world), slow_audio(world, "qwen-tts")
    first = client.post("/api/jobs/chatterbox/tts/slow", content="one").json()
    in_state(client, first, "running")
    second = client.post("/api/jobs/qwen-tts/tts/slow", content="two").json()
    assert "Chatterbox" in until(lambda: "GPU" in (m := get(client, second)["message"]) and m)
    fake.go = world.fakes["qwen-tts"].go = True
    in_state(client, second, "done")
    assert "unload chatterbox" in world.log


def test_follows_the_queue_of_a_service(client, world):
    fake = picture_queue(world)
    job = client.post("/api/jobs/qwen-image/generate").json()
    work = until(lambda: get(client, job)["jobs"])[0]
    fake.works[work["id"]] |= {"status": "running", "progress": {"step": 2, "total": 4}, "message": "Drawing", "started": 5.0}
    running = in_state(client, job, "running")
    assert (running["progress"], running["message"], running["started"]) == ({"step": 2, "total": 4}, "Drawing", 5.0)
    fake.works[work["id"]] |= {"status": "done", "images": [{"url": "/api/qwen-image/files/a.png"}]}
    done = in_state(client, job, "done")
    assert done["outputs"] == ["/api/qwen-image/files/a.png"] and client.get(done["result"]["url"]).json()["id"] == work["id"]


def test_several_works_in_one_job(client, world):
    fake = picture_queue(world, "framepack")
    fake.api.router.routes.sort(key=lambda r: r.path)
    job = client.post("/api/jobs/framepack/generate?many=2").json()
    works = until(lambda: get(client, job)["jobs"])
    fake.works[works[0]["id"]]["status"] = "done"
    assert until(lambda: (j := get(client, job))["progress"]["step"] and j)["message"].startswith("1 of 2 done")
    client.post(f"/api/jobs/{job['id']}/cancel")
    until(lambda: get(client, job)["finished"])
    assert [w["status"] for w in fake.works.values()] == ["done", "cancelled"]


def test_an_error_of_the_service(client, world):
    fake = picture_queue(world)
    job = client.post("/api/jobs/qwen-image/generate").json()
    work = until(lambda: get(client, job)["jobs"])[0]
    fake.works[work["id"]] |= {"status": "error", "error": "Out of memory"}
    assert in_state(client, job, "error")["error"] == "Out of memory"
    # a request it refuses, and a service that isn't there
    refused = client.post("/api/jobs/chatterbox/tts/turbo").json()
    assert "text" in in_state(client, refused, "error")["error"]
    assert client.get(f"/api/jobs/{refused['id']}/result").status_code == 422
    world.stop("chatterbox")
    gone = client.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hi"}).json()
    assert "not running" in in_state(client, gone, "error")["error"]
    assert client.get(f"/api/jobs/{gone['id']}/result?wait=true").status_code == 503


def test_a_service_that_forgot_the_work(client, world):
    fake = picture_queue(world)
    job = client.post("/api/jobs/qwen-image/generate").json()
    until(lambda: get(client, job)["jobs"])
    fake.works.clear()
    assert "stopped while it was working" in in_state(client, job, "error")["error"]


def test_direct_requests_are_listed_too(client, world):
    fake = picture_queue(world)
    answer = client.post("/api/qwen-image/generate").json()
    assert answer["status"] == "queued"
    [job] = client.get("/api/jobs").json()["jobs"]
    assert job["jobs"][0]["id"] == answer["id"] and job["path"] == "/api/qwen-image/generate"
    client.post(f"/api/jobs/{job['id']}/cancel")
    in_state(client, job, "cancelled")
    assert fake.works[answer["id"]]["status"] == "cancelled"


def test_an_answer_that_comes_bit_by_bit(client, world):
    fake = world.fakes["qwen-chat"]
    fake.go = asyncio.Event()

    @fake.api.post("/api/chats/{chat}/messages")
    async def ask(chat: str):
        async def words():
            yield b"data: one\n\n"
            yield b"data: two\n\n"
        return StreamingResponse(words(), media_type="text/event-stream")

    job = client.post("/api/jobs/qwen-chat/chats/c1/messages", json={"text": "Hi"}).json()
    r = client.get(f"/api/jobs/{job['id']}/result?wait=true")
    assert r.text == "data: one\n\ndata: two\n\n" and r.headers["content-type"].startswith("text/event-stream")
    assert client.post("/api/jobs/v1/chat/completions", json={}).json()["service"] == "qwen-chat"


def test_filters(client, world):
    slow_audio(world)
    for tag in ("a", "b"):
        client.get(f"/api/jobs/{client.post('/api/jobs/chatterbox/tts/turbo', data={'text': 'Hi'}, headers={'X-Job-Tag': tag}).json()['id']}?wait=true")
    waiting = client.post("/api/jobs/chatterbox/tts/slow", headers={"X-Job-Tag": "a"}).json()
    ids = lambda query: [j["id"] for j in client.get(f"/api/jobs?{query}").json()["jobs"]]  # noqa: E731
    assert len(ids("")) == 3 and ids("")[0] == waiting["id"]
    assert len(ids("tag=a")) == 2 and ids("tag=a&status=active") == [waiting["id"]] and len(ids("status=done")) == 2
    assert ids("service=wan") == [] and client.get("/api/jobs?limit=1").json()["total"] == 3
    assert client.get("/api/jobs?status=nonsense").status_code == 422
    assert client.delete("/api/jobs?tags=a").status_code == 422 and len(ids("")) == 3
    assert client.delete("/api/jobs?tag=a").json() == {"removed": 1} and len(ids("")) == 2
    assert client.delete("/api/jobs?status=all").json() == {"removed": 2}
    until(lambda: not ids(""))


def test_after_a_restart(make_world, tmp_path):
    world = make_world(jobs_dir=tmp_path)
    fake = slow_audio(world)
    picture_queue(world)
    with TestClient(world.app) as client:
        done = client.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hi"}).json()
        in_state(client, done, "done")
        running = client.post("/api/jobs/chatterbox/tts/slow", content="lost").json()
        in_state(client, running, "running")
        waiting = client.post("/api/jobs/chatterbox/tts/slow", content="kept").json()
        client.portal.call(world.app.state.jobs.close)
    (tmp_path / "half").mkdir()
    again = make_world(jobs_dir=tmp_path)
    fake = slow_audio(again)
    fake.go = True
    again.stop("chatterbox")  # it starts later than the gateway
    with TestClient(again.app) as client:
        client.portal.call(again.app.state.jobs.start)
        assert client.get(f"/api/jobs/{done['id']}/result").content == b"RIFF"
        assert "restarted" in get(client, running)["error"]
        assert get(client, waiting)["message"] == "Waiting for Chatterbox to start"
        again.transport.stopped.clear()
        in_state(client, waiting, "done")
        assert fake.seen == ["kept"] and not (tmp_path / "half").exists()


def test_a_restart_finds_the_work_of_a_service_again(make_world, tmp_path):
    world = make_world(jobs_dir=tmp_path)
    picture_queue(world)
    with TestClient(world.app) as client:
        job = client.post("/api/jobs/qwen-image/generate").json()
        work = until(lambda: get(client, job)["jobs"])[0]
        client.portal.call(world.app.state.jobs.close)
    again = make_world(jobs_dir=tmp_path)
    picture_queue(again).works[work["id"]] = work | {"status": "done"}
    with TestClient(again.app) as client:
        client.portal.call(again.app.state.jobs.start)
        in_state(client, job, "done")


def test_old_ones_go(client, world, monkeypatch):
    monkeypatch.setattr(jobs_module, "MAX_JOBS", 2)
    ids = []
    for _ in range(4):
        ids.append(client.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hi"}).json()["id"])
        client.get(f"/api/jobs/{ids[-1]}?wait=true")
    assert [j["id"] for j in client.get("/api/jobs").json()["jobs"]] == ids[:1:-1]
    assert len(list(world.app.state.jobs.folder.iterdir())) == 2


def test_pages_are_not_shown_and_secrets_not_stored(client, world):
    @world.fakes["chatterbox"].api.post("/api/tts/page")
    async def page():
        return Response("<script>", media_type="text/html")

    job = client.post("/api/jobs/chatterbox/tts/page", headers={"Authorization": "Bearer hush", "X-API-Key": "hush"}).json()
    in_state(client, job, "done")
    assert "hush" not in (world.app.state.jobs.folder / job["id"] / "job.json").read_text()
    r = client.get(f"/api/jobs/{job['id']}/result")
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["content-disposition"].startswith("attachment")
    assert client.post("/api/jobs/nobody/tts").status_code == 404 and client.get("/api/jobs/nobody").status_code == 404


def test_needs_the_password(make_world):
    with TestClient(make_world(password="me:secret").app) as client:
        assert client.get("/api/jobs").status_code == 401
        assert client.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hi"}).status_code == 401
        assert client.get("/api/jobs", headers={"Authorization": "Bearer secret"}).status_code == 200


def test_rules(tmp_path):
    rule = Rule(r"/api/projects/([^/]+)/run", follow="/api/projects/{1}", cancel="POST /api/projects/{1}/stop?by={job}")
    assert rule.fill(rule.cancel, "/api/projects/p1/run", job="j1") == "POST /api/projects/p1/stop?by=j1"
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "service.json").write_text(json.dumps({"id": "x", "name": "X", "url": "http://x", "jobs": [{"path": ".*", "folow": "/"}]}))
    with pytest.raises(ValueError, match="jobs.*folow"):
        load_services(tmp_path, {})
