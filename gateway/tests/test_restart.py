import time

from fastapi import Response
from fastapi.testclient import TestClient


def test_restarting_keeps_the_jobs_that_wait(world):
    asked = []
    world.fakes["code"].api.post("/api/restart", status_code=202)(lambda: asked.append(1) or {"restarting": ["gateway", "code"]})
    with TestClient(world.app) as c:
        assert c.get("/api/health").json()["started"]
        r = c.post("/api/restart")
        assert r.status_code == 202 and r.json()["restarting"] == ["gateway", "code"] and asked == [1]
        job, other = (c.post("/api/jobs/chatterbox/tts/turbo", data={"text": "hi"}).json()["id"] for _ in range(2))
        assert c.get(f"/api/jobs/{job}").json()["status"] == "queued" and world.log == []
        assert c.post(f"/api/jobs/{other}/cancel").is_success and c.get(f"/api/jobs/{other}").json()["status"] == "cancelled"
        c.portal.call(world.app.state.jobs.start)  # as the next process does
        for _ in range(200):
            if (now := c.get(f"/api/jobs/{job}").json()["status"]) not in ("queued", "running"):
                break
            time.sleep(0.01)
        assert now == "done" and "run chatterbox" in world.log


def test_a_restart_that_is_not_possible(world, client):
    world.fakes["code"].api.post("/api/restart")(lambda: Response('{"detail": "Docker can\'t be reached"}', 503))
    assert client.post("/api/restart").json()["detail"] == "Docker can't be reached"
    world.stop("code")
    assert client.post("/api/restart").status_code == 503
    assert not world.app.state.jobs.paused
