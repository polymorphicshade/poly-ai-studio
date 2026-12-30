"""ComfyUI, as a process that is only there while something is made: without it, no memory of the GPU or of the computer is taken.

It starts when a tool runs, stays for a few minutes in case that another one follows, and ends when another service needs the GPU."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import tempfile
from collections import deque
from collections.abc import AsyncIterator, Callable, Coroutine
from pathlib import Path
from typing import Any

import httpx
import websockets

from .config import Settings
from .node_info import flags

log = logging.getLogger("uvicorn.error")
PORT = 8188
CLIENT = "ai-studio"        # what the work is told to: only this service listens
START_TIMEOUT = 300         # seconds; the first start reads several GB of Python packages
STOP_TIMEOUT = 15
INTERRUPT_TIMEOUT = 20      # it only stops between two steps, and not while it loads a model
HEARTBEAT = 90              # the gateway sends a line every 15 seconds while a lease waits
ENDED = "ComfyUI stopped in the middle of the work. Most often the computer ran out of memory (RAM): try a smaller size, or stop other programs."

Say = Callable[[str], None]
Tell = Callable[[Any], None]
Keep = Callable[[dict[str, Any], Path], None]


class ComfyError(Exception):
    """ComfyUI couldn't do it. The message is for people."""


class Lease:
    """The gateway's word that nobody else uses the GPU. Kept as long as the connection is open."""

    def __init__(self, url: str, client: httpx.AsyncClient):
        self.url, self.client = url, client

    @contextlib.asynccontextmanager
    async def hold(self) -> AsyncIterator[None]:
        """Without the gateway, work goes on without a lease."""
        async with contextlib.AsyncExitStack() as stack:
            try:
                answer = await stack.enter_async_context(self.client.stream("GET", self.url, timeout=httpx.Timeout(HEARTBEAT, connect=10)))
                answer.raise_for_status()
                lines = answer.aiter_lines()
                async for line in lines:
                    if line.strip() == "granted":
                        break
                else:
                    raise httpx.RemoteProtocolError("it ended without an answer")
            except httpx.HTTPError as e:
                log.warning("No turn on the GPU from %s: %s. Going on without one.", self.url, str(e) or type(e).__name__)
            yield


class Comfy:
    def __init__(self, config: Settings, client: httpx.AsyncClient | None = None):
        self.config, self.address = config, f"127.0.0.1:{PORT}"
        self.client = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5), trust_env=False)
        self.lease = Lease(f"{config.gateway_url}/lease/pixel-art", self.client)
        self.busy = asyncio.Lock()             # held while it works, and while it starts or ends
        self.process: asyncio.subprocess.Process | None = None
        self.mode, self.ready = "", False
        self._home: tempfile.TemporaryDirectory | None = None
        self._said: deque[str] = deque(maxlen=30)
        self._reader: asyncio.Task | None = None
        self._idle: asyncio.TimerHandle | None = None

    @property
    def is_running(self) -> bool:
        return self.process is not None and self.process.returncode is None

    @property
    def is_busy(self) -> bool:
        return self.busy.locked()

    # ------------------------------------------------------------------ the process

    def _mode(self, graph: dict[str, Any]) -> str:
        """The large models for videos and for Qwen Image Edit come in the GGUF format. ComfyUI would move them to RAM to make room for the
        next one, which is more than 16 GB can take. Without its cache, it lets go of each model when its work is done."""
        if self.config.keep_in_ram:
            return ""
        return "large" if any(node["class_type"].endswith("GGUF") for node in graph.values()) else "usual"

    def _command(self, mode: str) -> list[str]:
        config = self.config
        memory = {"": [], "large": ["--disable-pinned-memory", "--cache-none"], "usual": ["--disable-pinned-memory", "--cache-ram", "4"]}[mode]
        return [config.comfyui_python, "main.py", *flags(PORT, self._home.name), "--models-directory", str(config.models_dir.resolve()),
                "--input-directory", str(config.input_dir.resolve()), "--output-directory", str(config.outputs_dir.resolve()),
                "--preview-method", "auto", *memory, *config.comfyui_args]

    async def _start(self, mode: str, say: Say) -> None:
        if self.is_running and self.ready and self.mode == mode:
            return
        await self._end()
        say("Starting ComfyUI")
        self._home = tempfile.TemporaryDirectory(prefix="comfyui-", ignore_cleanup_errors=True)
        self._said.clear()
        env = {**os.environ, "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"}
        try:
            self.process = await asyncio.create_subprocess_exec(*self._command(mode), cwd=self.config.comfyui_dir, env=env, stdin=asyncio.subprocess.DEVNULL,
                                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, limit=2**20)
        except OSError as e:
            raise ComfyError(f"ComfyUI can't be started: {e}") from e
        self.mode, self._reader = mode, asyncio.create_task(self._read(self.process))
        for _ in range(START_TIMEOUT * 2):
            if not self.is_running:
                raise ComfyError("ComfyUI didn't start. The last it said was:\n" + "\n".join([*self._said][-8:]))
            try:
                if (await self.client.get(f"http://{self.address}/system_stats", timeout=5)).status_code == 200:
                    self.ready = True
                    return
            except httpx.HTTPError:
                pass
            await asyncio.sleep(0.5)
        await self._end()
        raise ComfyError("ComfyUI didn't start in time")

    async def _read(self, process: asyncio.subprocess.Process) -> None:
        """Its words go to this container's log, and the last of them are kept to explain errors."""
        while True:
            try:
                line = await process.stdout.readline()
            except ValueError:  # a line without an end, such as from a progress bar
                continue
            if not line:
                return
            said = line.decode("utf-8", "replace").rstrip()
            if said:
                self._said.append(said.rpartition("\r")[2][:500])
                print(said, file=sys.stderr, flush=True)

    async def _end(self) -> None:
        self._stay()
        self.ready = False
        process, self.process = self.process, None
        if process is not None and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), STOP_TIMEOUT)
            except asyncio.TimeoutError:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if self._reader:
            self._reader.cancel()
            self._reader = None
        if self._home:
            self._home.cleanup()
            self._home = None

    def _stay(self, then: Callable[[], None] | None = None) -> None:
        """Forgets about ending later, or begins to wait for it."""
        if self._idle:
            self._idle.cancel()
        minutes = self.config.idle_minutes
        self._idle = asyncio.get_running_loop().call_later(minutes * 60, then) if then and minutes else None

    def _end_later(self) -> None:
        async def end() -> None:
            if not self.busy.locked():
                async with self.busy:
                    await self._end()

        self._ending = asyncio.create_task(end())

    async def unload(self) -> bool:
        """Ends it when its work is done. Says whether it was there."""
        async with self.busy:
            there = self.is_running
            await self._end()
            return there

    def kill(self) -> None:
        if self.is_running:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()

    async def close(self) -> None:
        await self._end()
        await self.client.aclose()

    # ------------------------------------------------------------------ work

    async def work(self, run_id: str, graph: dict[str, Any], say: Say, tell: Tell, keep: Keep) -> dict[str, Any]:
        """Runs a workflow, and returns how it ended. ``say``: what is being waited for. ``tell`` gets all of ComfyUI's messages, which are
        JSON or a preview. ``keep`` gets what a node made and the folder for temporary files, as soon as they are there. Cancel it to stop."""
        say("Waiting for the GPU")
        async with self.lease.hold(), self.busy:
            self._stay()
            try:
                await self._start(self._mode(graph), say)
                say("")
                return await self._stoppable(run_id, self._run(run_id, graph, tell, keep))
            finally:
                self._stay(self._end_later)

    async def _stoppable(self, run_id: str, work: Coroutine[Any, Any, dict[str, Any]]) -> dict[str, Any]:
        """Others may only have the GPU when ComfyUI has really stopped."""
        task = asyncio.ensure_future(work)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            with contextlib.suppress(httpx.HTTPError):
                await self.client.post(f"http://{self.address}/interrupt", json={"prompt_id": run_id})
            if not (await asyncio.wait({task}, timeout=INTERRUPT_TIMEOUT))[0]:
                self.kill()
                await asyncio.wait({task})
            if not task.cancelled():
                task.exception()  # nobody needs it any more
            raise

    async def _run(self, run_id: str, graph: dict[str, Any], tell: Tell, keep: Keep) -> dict[str, Any]:
        temporary = Path(self._home.name) / "temp"
        try:
            async with websockets.connect(f"ws://{self.address}/ws?clientId={CLIENT}", max_size=None, ping_interval=None, proxy=None) as ws:
                answer = await self.client.post(f"http://{self.address}/prompt", json={"prompt": graph, "prompt_id": run_id, "client_id": CLIENT})
                if answer.status_code != 200:
                    raise ComfyError(problem(answer, graph))
                skipped = wrong(answer.json().get("node_errors") or {}, graph)
                async for message in ws:
                    if isinstance(message, bytes):
                        tell(message)
                        continue
                    said = json.loads(message)
                    about = said.get("data") or {}
                    if about.get("prompt_id") != run_id:
                        continue
                    if said["type"] == "executed" and about.get("output"):
                        keep(about, temporary)
                    tell(said)
                    if said["type"] in ("execution_success", "execution_error", "execution_interrupted"):
                        return {"end": said["type"], "about": about, "skipped": skipped}
        except (OSError, websockets.WebSocketException, httpx.HTTPError) as e:
            raise ComfyError(ENDED) from e
        raise ComfyError(ENDED)


def wrong(errors: dict[str, Any], graph: dict[str, Any]) -> str:
    """What ComfyUI doesn't like about some nodes."""
    lines = []
    for number, node in errors.items():
        title = graph.get(number, {}).get("_meta", {}).get("title") or node.get("class_type") or number
        lines += [f"{title}: {e.get('message')}" + (f" ({e['details']})" if e.get("details") else "") for e in node.get("errors") or []]
    return "\n".join(lines)


def problem(answer: httpx.Response, graph: dict[str, Any]) -> str:
    try:
        body = answer.json()
    except ValueError:
        return f"ComfyUI answers {answer.status_code}"
    error = body.get("error")
    first = error.get("message") if isinstance(error, dict) else error
    return "\n".join(filter(None, [str(first or "ComfyUI can't run this"), wrong(body.get("node_errors") or {}, graph)]))
