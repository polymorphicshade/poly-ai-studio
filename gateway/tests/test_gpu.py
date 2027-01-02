import asyncio
import subprocess
import threading

import httpx
from fastapi import Request
from fastapi.testclient import TestClient
from live import eventually, serve

from gateway import gpu
from gateway.app import create_inner_app
from gateway.gpu import GpuGate


def play(*steps):
    """Runs (start delay, service, duration, options) through one gate and returns what happened when."""
    events = []

    async def request(gate, delay, service, duration, exclusive=True, lease=False):
        await asyncio.sleep(delay)

        async def free():
            events.append(f"free for {service}")

        async with gate.use(service, free if exclusive else None, lease):
            events.append(f"start {service}")
            await asyncio.sleep(duration)
            events.append(f"end {service}")

    async def run():
        gate = GpuGate()
        await asyncio.wait_for(asyncio.gather(*(request(gate, *s) for s in steps)), 5)
        for counter in (gate.active, gate.waiting, gate._requests):
            assert not any(counter.values())

    asyncio.run(run())
    return events


def starts(events):
    return [e.removeprefix("start ") for e in events if e.startswith("start")]


def test_services_take_turns():
    assert play((0, "a", 0.1), (0.02, "b", 0.01)) == ["free for a", "start a", "end a", "free for b", "start b", "end b"]


def test_requests_for_one_service_run_together():
    assert play((0, "a", 0.1), (0.02, "a", 0.01)) == ["free for a", "start a", "free for a", "start a", "end a", "end a"]


def test_turns_are_first_come_first_served():
    # The second "a" arrives while "b" waits, so it goes after "b" rather than keeping it waiting.
    assert starts(play((0, "a", 0.15), (0.03, "b", 0.03), (0.06, "a", 0.01))) == ["a", "b", "a"]


def test_non_exclusive_requests_start_at_once():
    assert play((0, "a", 0.1), (0.02, "b", 0.01, False)) == ["free for a", "start a", "start b", "end b", "end a"]


def test_a_lease_inside_a_request_never_waits():
    # A request to change the checkpoint makes the webui ask for a lease before it answers: with "b" waiting
    # for that request to end, a lease that queued behind "b" would hang all three.
    got = play((0, "a", 0.2), (0.03, "b", 0.01), (0.06, "a", 0.05, True, True))
    assert got == ["free for a", "start a", "start a", "end a", "end a", "free for b", "start b", "end b"]


def test_leases_wait_their_turn():
    got = play((0, "a", 0.15, True, True), (0.03, "b", 0.03), (0.06, "a", 0.01, True, True))
    assert starts(got) == ["a", "b", "a"]


def test_giving_up_while_waiting_lets_the_next_one_in():
    async def run():
        gate, order = GpuGate(), []

        async def free():
            pass

        async def use(service, duration):
            async with gate.use(service, free):
                order.append(service)
                await asyncio.sleep(duration)

        first = asyncio.create_task(use("a", 0.1))
        await asyncio.sleep(0.01)
        quitter = asyncio.create_task(use("b", 0.1))
        await asyncio.sleep(0.01)
        last = asyncio.create_task(use("c", 0))
        await asyncio.sleep(0.01)
        quitter.cancel()
        await asyncio.wait_for(asyncio.gather(first, last), 5)
        assert order == ["a", "c"] and not any(gate.waiting.values())

    asyncio.run(run())


def test_read_gpus(monkeypatch):
    def fake(out):
        monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout=out))

    fake("0, NVIDIA GeForce RTX 3090, 6144, 24576, 12, 41\n1, Odd, [N/A], [N/A], [N/A], [N/A]\n")
    assert gpu.read_gpus() == [{"index": 0, "name": "NVIDIA GeForce RTX 3090", "used_gb": 6.0, "total_gb": 24.0, "load_percent": 12.0, "temperature_c": 41.0}]

    def missing(*a, **k):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    assert gpu.read_gpus() == []


# ---------------------------------------------------------------------------- the webui's side of a lease

def load_webui_lease(monkeypatch, url):
    """services/stable-diffusion-webui/modules/gpu_lease.py, without the rest of the webui."""
    import importlib.util
    import sys
    import types

    from conftest import SERVICES

    modules = types.ModuleType("modules")
    modules.errors = types.SimpleNamespace(print_error_explanation=lambda message: modules.printed.append(message))
    modules.printed = []
    monkeypatch.setitem(sys.modules, "modules", modules)
    monkeypatch.setenv("GPU_LEASE_URL", url)
    spec = importlib.util.spec_from_file_location("gpu_lease", SERVICES / "stable-diffusion-webui" / "modules" / "gpu_lease.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, modules.printed


def test_the_webui_gets_and_returns_the_gpu(world, monkeypatch):
    monkeypatch.setattr("gateway.app.HEARTBEAT", 0.1)
    active = world.hub.gate.active
    world.fakes["qwen-image"].loaded, world.fakes["qwen-image"].busy = ["x"], True
    with serve(create_inner_app(world.hub)) as port:
        lease, printed = load_webui_lease(monkeypatch, f"http://127.0.0.1:{port}/lease/stable-diffusion")
        order = []

        def generate():
            with lease.hold():
                order.append("generating")
                assert active["stable-diffusion"] == 1 and not world.fakes["qwen-image"].loaded

        thread = threading.Thread(target=generate)
        thread.start()
        eventually(lambda: world.hub.gate.waiting["stable-diffusion"] == 1)
        thread.join(0.4)  # some heartbeats later
        assert not order
        world.fakes["qwen-image"].busy = False
        thread.join(5)
        assert order == ["generating"] and not printed
        eventually(lambda: not active["stable-diffusion"])

        # A webui that stops while it waits gives up its place.
        world.fakes["qwen-image"].busy = True
        with httpx.Client(trust_env=False) as client, client.stream("GET", lease.URL) as r:
            assert next(r.iter_lines()) == "waiting"
        eventually(lambda: not world.hub.gate.waiting["stable-diffusion"])
        world.fakes["qwen-image"].busy = False


def test_a_service_uses_the_others(make_world, tmp_path):
    """Character asks inside for text and speech: no password, a turn on the GPU for each request, and nothing stored twice."""
    world = make_world(password="secret", outputs_dir=tmp_path)
    world.fakes["qwen-image"].loaded = ["x"]
    world.stop("qwen-tts")
    with TestClient(create_inner_app(world.hub, world.preferences)) as inner:
        assert inner.post("/v1/chat/completions", json={}).json() == {"ok": True}
        assert not world.fakes["qwen-image"].loaded and world.log[-1] == "run qwen-chat"
        assert "unload character" not in world.log and "unload chatterbox" in world.log
        assert inner.post("/api/chatterbox/tts/turbo", data={"text": "Hi"}).content == b"RIFF" and not list(tmp_path.iterdir())
        assert {s["id"] for s in inner.get("/api/status").json()["services"]} == set(world.hub.services)
        r = inner.post("/api/qwen-tts/tts/turbo", data={"text": "Hi"})
        assert r.status_code == 503 and r.json() == {"detail": "Qwen TTS is not running"}
        assert inner.get("/api/nothing").status_code == 404
    with TestClient(world.app) as outside:
        assert outside.get("/api/status").status_code == 401


def test_workflows_have_the_jobs_too(make_world):
    """n8n's node sends its work to the inner port as jobs. They are the same ones as outside."""
    world = make_world(password="secret")
    with TestClient(create_inner_app(world.hub, world.preferences, jobs=world.app.state.jobs)) as inner:
        job = inner.post("/api/jobs/chatterbox/tts/turbo", data={"text": "Hi"}, headers={"X-Job-Tag": "n8n"})
        assert job.status_code == 202 and world.app.state.jobs.jobs[job.json()["id"]].tag == "n8n"
        assert inner.get("/api/jobs", params={"tag": "n8n"}).json()["total"] == 1 and inner.get("/api/jobs/none").status_code == 404
        assert inner.post(f"/api/jobs/{job.json()['id']}/cancel").status_code == 200


def test_programs_inside_are_nobody(make_world):
    """Only people see the notebook's private pages, and a workflow that a model has built isn't one of them."""
    world = make_world()
    seen = []

    @world.fakes["notebook"].api.get("/api/pages/{name}")
    def page(name: str, request: Request):
        seen.append(request.headers.get("x-private-pages"))
        return {}

    person = {"X-Private-Pages": "show"}
    with TestClient(world.app) as outside, TestClient(create_inner_app(world.hub, world.preferences)) as inner:
        outside.get("/api/notebook/pages/Keys", headers=person)
        inner.get("/api/notebook/pages/Keys", headers=person)
    assert seen == ["show", None]


def test_the_webui_works_without_a_gateway(monkeypatch):
    lease, printed = load_webui_lease(monkeypatch, "http://127.0.0.1:9/lease/stable-diffusion")
    with lease.hold():
        pass
    assert "without one" in printed[0]
    lease, printed = load_webui_lease(monkeypatch, "")
    with lease.hold():
        assert not printed


def test_read_ram(tmp_path):
    file = tmp_path / "meminfo"
    file.write_text("MemTotal:       67108864 kB\nMemFree:         1000000 kB\nMemAvailable:   50331648 kB\nHugePages_Total:       0\n")
    assert gpu.read_ram(str(file)) == {"used_gb": 16.0, "total_gb": 64.0}
    file.write_text("nothing useful\n")
    assert gpu.read_ram(str(file)) is None and gpu.read_ram(str(tmp_path / "missing")) is None
