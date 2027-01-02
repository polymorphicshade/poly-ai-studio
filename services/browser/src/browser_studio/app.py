"""The REST API. AI Studio's gateway serves /api/... as /api/browser/..."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from studio_common.agent import Agent, Settings, ToolError
from studio_common.attachments import AttachmentError, Largest, file_name, read_uploads, too_large
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Runs
from studio_common.screen import STATUS, Viewer, join

from . import __version__, mcp
from .config import Settings as Config
from .devtools import BrowserError, Control, Devtools
from .tabs import STORE, Browser, Tab, address
from .tools import Tools, definitions
from .work import BrowserJob

DESCRIPTION = """A Chromium browser with uBlock Origin, which people see and use in AI Studio, and in which a language model can work.

The model is Qwen Chat, or one of Anthropic's or OpenRouter's with a key in the settings of AI Studio. Other programs use this API, and models of other
programs the same tools over MCP, at `/api/browser/mcp`.

There is one browser. Its tabs, logins and add-ons are kept when it is closed."""

log = logging.getLogger("uvicorn.error")
ALL = "browser"  # there is one chat, since there is one browser
FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a picture never changes
JPEG = {200: {"content": {"image/jpeg": {}}}}
ANY = {200: {"content": {"application/octet-stream": {}}}}


class Open(BaseModel):
    url: str = Field("", max_length=8000, description="Empty: a new tab. `add-ons`: the Chrome Web Store, for adding some")


class Use(BaseModel):
    given: dict[str, Any] = Field(default_factory=dict, description="As `input_schema` in `GET /api/tools` says")


def create_app(config: Config, http_client: Any = None, control: Any = None, devtools: Any = None) -> FastAPI:
    """The others are for tests, instead of the network to the models and of a browser."""
    agent, browser = Agent(config.gateway_url, http_client), Browser(control or Control(config.control_url), devtools or Devtools(config.devtools_url), config.files_dir, config.browser_files)
    runs, chat, others = Runs(agent), Chat(config.data_dir, Settings(steps=60)), Tools(browser, 20_000)  # others: for other programs
    viewers, last = 0, None  # who looks at it, and the tab that the model used last

    def busy() -> bool:
        return not runs.is_idle(ALL) or others.turn.locked()

    async def look_after() -> None:
        """Closes the browser when nobody has needed it for a while, and lets go of its tabs a little earlier."""
        while True:
            await asyncio.sleep(30)
            with contextlib.suppress(BrowserError):
                if viewers:
                    browser.used = time.monotonic()
                elif config.idle and time.monotonic() - browser.used > config.idle * 60 and not busy() and not browser.downloading and (await browser.state())["running"]:
                    log.info("Nobody has used the browser for %g minutes, so it is closed", config.idle)
                    await browser.close()
                if browser.devtools.connected and not busy() and time.monotonic() - worked > 300:
                    await browser.release()

    worked = time.monotonic()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        watch = asyncio.create_task(look_after())
        yield
        watch.cancel()
        await runs.close()
        await browser.release()
        await agent.close()

    app = FastAPI(title="Browser", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int | None) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status or getattr(e, "status", 500))

    for error, status in ((NotFound, 404), (ToolError, 422), (Busy, 409), (BrowserError, 502), (AttachmentError, None)):
        answers(error, status)

    def shown() -> dict[str, Any]:
        return {"settings": chat.settings.model_dump(), "chat": chat.entries, "run": runs.status(ALL)}

    def row(tab: Tab) -> dict[str, Any]:
        return {"tab": tab.number, "title": tab.title, "url": tab.url}

    async def store(upload: UploadFile, largest: int) -> str:
        """Puts a file into the folder, under a name that is free."""
        name = re.sub(r'[\\/:*?|]', " ", file_name(upload)).strip(". ") or "file"
        path, n = config.files_dir / name, 1
        config.files_dir.mkdir(parents=True, exist_ok=True)
        while path.exists():
            n += 1
            path = config.files_dir / f"{Path(name).stem} ({n}){Path(name).suffix}"
        await upload.seek(0)
        size = 0
        try:
            with path.open("xb") as file:
                while data := await upload.read(1 << 20):
                    size += len(data)
                    if size > largest:
                        raise AttachmentError(too_large(name, largest), 413)
                    file.write(data)
        except AttachmentError:
            path.unlink(missing_ok=True)
            raise
        return path.name

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        """``problem`` says why the browser can't be used right now, if so."""
        problem = None
        try:
            await browser.state()
        except BrowserError as e:
            problem = str(e)
        return {"ok": True, "version": __version__, "loaded": [], "problem": problem}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services, and the browser doesn't use the GPU."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ the browser

    @app.get("/api/state", tags=["browser"], summary="Whether the browser is open")
    async def state():
        """``problem`` says why it can't be used, if so. Web browsers only show it on a page they got over https: ``https_port`` is AI Studio's, 0 if there is none."""
        problem, now = None, {"running": False, "starting": False}
        try:
            now = await browser.state()
        except BrowserError as e:
            problem = str(e)
        return {"problem": problem, "https_port": config.https_port, **now}

    @app.post("/api/open", tags=["browser"], status_code=204, summary="Open the browser, and maybe a page in it")
    async def open_browser(what: Open | None = None):
        """To see it: ``/api/view/``."""
        await browser.open()
        if what and what.url:
            await browser.people(STORE if what.url == "add-ons" else address(what.url))

    @app.post("/api/close", tags=["browser"], status_code=204, summary="Close the browser")
    async def close_browser():
        """This frees its memory. Its tabs, logins and add-ons are there again when it is opened."""
        runs.must_be_idle(ALL)
        await browser.close()

    async def stream(ws: WebSocket) -> None:
        nonlocal viewers
        viewers += 1
        try:
            await join(ws, config.stream_url)
        finally:
            viewers -= 1
            browser.used = time.monotonic()

    app.add_api_websocket_route("/api/view/api/websockets", stream)

    @app.get("/api/view/api/status", include_in_schema=False)
    async def stream_status():
        return STATUS

    if config.viewer_dir.is_dir():  # it is part of the image
        app.mount("/api/view", Viewer(config.viewer_dir))

    # ------------------------------------------------------------------ other programs

    async def use_tool(name: str, given: dict[str, Any]) -> str | list[dict[str, Any]]:
        nonlocal worked
        try:
            return await others.use(name, given, lambda **_: None)
        finally:
            worked = time.monotonic()

    @app.get("/api/tabs", tags=["programs"], summary="The tabs with web pages")
    async def tabs():
        """Nothing is opened for this: without a browser, there are none."""
        nonlocal worked
        if not (await browser.state())["running"]:
            return []
        worked = time.monotonic()
        return [row(t) for t in await browser.list()]

    @app.get("/api/tools", tags=["programs"], summary="What can be done in the browser")
    async def tools():
        """The same as over MCP, and as the model in AI Studio's chat can do."""
        return definitions()

    @app.post("/api/tools/{name}", tags=["programs"], summary="Do something in the browser")
    async def tool(name: str, use: Use):
        """Such as `open_page` with `{"given": {"url": "https://example.com"}}`. The browser is opened if it isn't. The answer has ``content``: parts that are a ``text``, or an ``image`` in base64."""
        if name not in {t["name"] for t in definitions()}:
            raise NotFound(f"There is no tool called {name}")
        return {"content": mcp.parts(await use_tool(name, use.given))}

    @app.post("/api/mcp", tags=["programs"], summary="The Model Context Protocol, for other programs' models", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object"}}}}})
    async def mcp_message(request: Request):
        """Streamable HTTP without sessions: one JSON-RPC message in each request, answered with JSON. The tools read and use web pages."""
        nonlocal worked
        try:
            message = await request.json()
        except ValueError:
            return JSONResponse(mcp.error(None, -32700, "This isn't JSON"), 400)
        worked = time.monotonic()
        if isinstance(message, list):  # older versions of the protocol allow several at once
            found: Any = [a for m in message if (a := await mcp.answer(m, others)) is not None] or None
        else:
            found = await mcp.answer(message, others)
        worked = time.monotonic()
        return JSONResponse(found) if found is not None else Response(status_code=202)

    @app.get("/api/mcp", tags=["programs"], include_in_schema=False)
    @app.delete("/api/mcp", tags=["programs"], include_in_schema=False)
    async def mcp_stream():
        return JSONResponse({"detail": "There are no streams and no sessions here. Send a POST"}, 405, {"Allow": "POST"})

    # ------------------------------------------------------------------ files

    @app.get("/api/files", tags=["files"], summary="What was downloaded, and what was put there")
    async def files():
        """The newest first. They are in AI Studio's file manager, too. ``done``: it is completely there."""
        return browser.list_files()

    @app.post("/api/files", tags=["files"], status_code=201, summary="Put a file there, to give it to a web page")
    async def add_file(file: UploadFile, largest: Largest):
        """In the browser, it is in the folder that opens when a page asks for a file. A name that is taken gets a number."""
        return {"name": await store(file, largest)}

    @app.get("/api/files/{name}", tags=["files"], response_class=FileResponse, responses=ANY, summary="Download a file")
    async def get_file(name: str):
        try:
            path = browser.file(name)
        except ToolError as e:
            raise NotFound("No such file") from e
        # It comes from the web, so it is never shown as a page of AI Studio
        return FileResponse(path, media_type="application/octet-stream", filename=name, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"})

    @app.delete("/api/files/{name}", tags=["files"], status_code=204, summary="Delete a file")
    async def delete_file(name: str):
        try:
            browser.file(name).unlink(missing_ok=True)
        except ToolError as e:
            raise NotFound("No such file") from e

    # ------------------------------------------------------------------ the model

    @app.get("/api/chat", tags=["model"], summary="What the model was asked for, and what it did")
    async def get_chat():
        """``run`` says what it is doing now. ``settings`` says which model it is."""
        return shown()

    @app.patch("/api/chat", tags=["model"], summary="Choose the model")
    async def settings(new: dict[str, Any]):
        """Only what changes of ``settings``."""
        runs.must_be_idle(ALL)
        try:
            chat.settings = chat.settings.changed(new)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        chat.save()
        return shown()

    @app.post("/api/ask", tags=["model"], status_code=202, summary="Ask the model to do something in the browser")
    async def ask(largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What you want to know, or what should be done"),
                  files: list[UploadFile] = File([], description="Up to 8 files to go by: pictures, PDFs and text files of any kind. They are put into the browser's folder, too, so the model can give them to a page")):
        """It begins with the page that is open. The browser is opened if it isn't. The work goes on by itself: ask for the chat to follow it."""
        nonlocal last
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        runs.must_be_idle(ALL)
        given = await read_uploads(files, chat.settings.sees, largest=largest)
        names = [await store(f, largest) for f in files]
        runs.must_be_idle(ALL)  # somebody may have asked meanwhile

        def done(tab: Tab | None) -> None:
            nonlocal last, worked
            last, worked = tab, time.monotonic()
        runs.ask(ALL, chat, prompt.strip(), given, BrowserJob(browser, chat, last, names, done))
        return shown()

    @app.post("/api/stop", tags=["model"], summary="Stop the model. What it did so far stays")
    async def stop():
        await runs.stop(ALL)
        return shown()

    @app.delete("/api/chat", tags=["model"], summary="Forget what was said")
    async def clear():
        """The browser stays as it is."""
        runs.must_be_idle(ALL)
        chat.clear()
        return shown()

    @app.get("/api/chat/images/{name}", tags=["model"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def picture(name: str):
        return FileResponse(chat.image(name), media_type="image/jpeg", headers=FOREVER)

    return app
