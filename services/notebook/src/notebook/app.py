"""The REST API. AI Studio's gateway serves /api/... as /api/notebook/..."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from studio_common.agent import Agent, ToolError
from studio_common.attachments import AttachmentError, Largest, read_uploads
from studio_common.chats import Chat, NotFound
from studio_common.runs import Busy, Runs

from . import __version__
from .config import Settings as Config
from .links import same
from .pages import Notebook, Page, PageError
from .speech import Speech, SpeechError, tidied
from .work import NotebookJob, changed

DESCRIPTION = """A notebook: pages in Markdown that link to each other. People write in them, and so does a language model that is asked to: Qwen Chat, or one of
Anthropic's or OpenRouter's with a key in the settings of AI Studio.

The pages are files in a Git repository, and every version of them is a commit.

A page can be kept from models. Then it is left out or refused wherever something is asked for without the header `X-Private-Pages: show`, which the web UI sends
and a model can't."""

FOREVER = {"Cache-Control": "private, max-age=31536000, immutable"}  # a picture never changes
JPEG = {200: {"content": {"image/jpeg": {}}}}
KEY = "notebook"        # there is only one conversation
LOOK_EVERY = 15         # seconds, for what isn't a commit yet
LONGEST_AUDIO = 100 * 2**20  # bytes: about half an hour

log = logging.getLogger("uvicorn.error")


class NewPage(BaseModel):
    name: str
    text: str = ""


class PageText(BaseModel):
    text: str
    base: str = Field(description="`version` of the page that this was made from. If there is a newer one, nothing is stored, and the answer is 409")


class Written(BaseModel):
    page: str = Field(description="The page's name. There doesn't have to be one yet")
    text: str = Field(description="In Markdown")
    replace: str = Field("", description="The part of the page that `text` takes the place of, exactly as it is written there. It has to be there only once. Empty: the text goes to the end of the page")
    whole: bool = Field(False, description="`text` takes the place of everything in the page")
    by: str = Field("Chat", max_length=100, description="Who did it, for the history")


class NewName(BaseModel):
    name: str


class Private(BaseModel):
    private: bool = Field(description="true: no model can read, find or change the page")


class Restore(BaseModel):
    version: str = Field(description="`id` of a version in the page's history")
    name: str | None = Field(None, description="What the page was called then, if it was something else")


class ChangeSettings(BaseModel):
    settings: dict[str, Any] = Field(description="Only those that change: `provider`, `model`, `effort`, `sees`, `steps`")


def _shows(header: Annotated[str | None, Header(alias="X-Private-Pages", description="`show`: a person is asking. Without it, pages that are kept from models aren't there")] = None) -> bool:
    return header == "show"


# Whoever doesn't say that a person is asking is taken for a model. So nothing that is added here later can forget to keep something from them.
Shows = Annotated[bool, Depends(_shows)]


def create_app(config: Config, http_client: Any = None, speech_transport: Any = None) -> FastAPI:
    """``http_client`` and ``speech_transport``: for tests, instead of the network to the models and to the speech services."""
    agent, book = Agent(config.gateway_url, http_client), Notebook(config.data_dir / "pages")
    runs, chat, writing = Runs(agent), Chat(config.data_dir / "chat"), asyncio.Lock()
    speech = Speech(config.gateway_url, speech_transport)

    async def keep_now_and_then() -> None:
        while True:
            await asyncio.sleep(LOOK_EVERY)
            try:
                await book.keep(patient=True)
            except (PageError, OSError) as e:
                log.warning("What was written couldn't be put into the history: %s", e)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await book.open()
        keeping = asyncio.create_task(keep_now_and_then())
        yield
        await runs.close()
        await agent.close()
        await speech.close()
        async with book.lock:  # not in the middle of a commit
            keeping.cancel()
        await book.keep()

    app = FastAPI(title="Notebook", version=__version__, description=DESCRIPTION, lifespan=lifespan)

    def answers(error: type[Exception], status: int | None) -> None:
        @app.exception_handler(error)
        async def handler(_: Request, e: Exception):
            return JSONResponse({"detail": str(e)}, status or getattr(e, "status", 500))

    for error, status in ((NotFound, 404), (Busy, 409), (PageError, None), (AttachmentError, None), (SpeechError, None)):
        answers(error, status)

    def may(shows: bool, *names: str) -> None:
        for name in names:
            if not shows and book.is_private(name):
                raise PageError(f"The user keeps {name} from models", 403)

    def may_look_back(shows: bool) -> None:
        """Earlier versions can have what is private now, in pages with other names. So it is all of them or none."""
        if not shows and book.private():
            raise PageError("The history isn't shown, because some pages are kept from models", 403)

    def shown(page: Page, shows: bool) -> dict[str, Any]:
        hidden = book.private()
        return {"name": page.name, "text": page.text, "version": page.version, "updated": page.updated, "private": same(page.name) in hidden,
                "linked_from": [n for n in book.linked_from(page.name) if shows or same(n) not in hidden]}

    def talk(shows: bool) -> dict[str, Any]:
        """What was said can have parts of a page that is private now."""
        return {"settings": chat.settings.model_dump(), "chat": chat.entries if shows or not book.private() else [], "run": runs.status(KEY)}

    # ------------------------------------------------------------------ service

    @app.get("/api/health", tags=["service"])
    async def health():
        return {"ok": True, "version": __version__, "loaded": []}

    @app.post("/api/unload", tags=["service"])
    async def unload(wait: bool = False):
        """There is nothing to unload: the models belong to other services."""
        return {"unloaded": [], "vram": None}

    # ------------------------------------------------------------------ pages

    @app.get("/api/pages", tags=["pages"], summary="All pages, by name")
    async def pages(shows: Shows):
        """``version`` is different whenever a page is. ``private``: it is kept from models."""
        hidden = book.private()
        return [row | {"private": same(row["name"]) in hidden} for row in book.list() if shows or same(row["name"]) not in hidden]

    @app.post("/api/pages", tags=["pages"], status_code=201, summary="Add a page")
    async def create(new: NewPage, shows: Shows):
        may(shows, new.name)
        return shown(await book.write(new.name, new.text, ""), shows)

    @app.get("/api/pages/{name}", tags=["pages"], summary="A page")
    async def get(name: str, shows: Shows):
        """``linked_from`` has the names of the pages with a link to it."""
        may(shows, name)
        return shown(book.read(name), shows)

    @app.put("/api/pages/{name}", tags=["pages"], summary="Change what is in a page")
    async def put(name: str, new: PageText, shows: Shows):
        """It becomes a version in the history when nothing has changed for two minutes, or before a model begins to work."""
        if not new.base:
            raise HTTPException(422, "base is missing: the version of the page that this was made from")
        may(shows, name)
        return shown(await book.write(name, new.text, new.base), shows)

    @app.put("/api/pages/{name}/private", tags=["pages"], summary="Keep a page from models, or not any more")
    async def set_private(name: str, new: Private, shows: Shows):
        """Models can't read, find, change or delete it then, neither here nor in other parts of AI Studio, and its earlier versions neither. They aren't told
        again what was said in the conversation until now, because parts of the page can be in it. Only a person can change this: it needs the header."""
        if not shows:
            raise HTTPException(403, "Only a person can change this")
        runs.must_be_idle(KEY)
        page = await book.set_private(name, new.private)
        if new.private and any(not e.get("forgotten") for e in chat.entries):
            for entry in chat.entries:
                entry["forgotten"] = True
            chat.save()
        return shown(page, shows)

    @app.post("/api/pages/{name}/rename", tags=["pages"], summary="Give a page another name")
    async def rename(name: str, new: NewName, shows: Shows):
        """Links to it in other pages are changed, too."""
        may(shows, name, new.name)
        runs.must_be_idle(KEY)
        return shown((await book.rename(name, new.name))[0], shows)

    @app.delete("/api/pages/{name}", tags=["pages"], status_code=204, summary="Delete a page")
    async def delete(name: str, shows: Shows):
        """It stays in the history: undo the version in which it was deleted to get it back."""
        may(shows, name)
        runs.must_be_idle(KEY)
        await book.delete(name)

    @app.post("/api/write", tags=["pages"], summary="Write something into a page, as one version")
    async def write(new: Written):
        """For the models in other parts of AI Studio, which don't keep the `version` of a page that they have read. It makes the page, adds to its end, or
        changes a part of it, and can be undone in the history."""
        runs.must_be_idle(KEY)
        name = new.page.strip().removeprefix("[[").removesuffix("]]").removesuffix(".md")
        async with writing:  # a model can ask for several at once
            may(False, name)  # this is for models
            await book.keep()  # what people wrote before is a version of its own
            found = book.find(name)
            old = book.read(found) if found else None
            if new.replace and not new.whole:
                if old is None:
                    raise PageError(f"There is no page called {name}", 404)
                try:
                    text = changed(old.text, [{"old": new.replace, "new": new.text}])
                except ToolError as e:
                    raise PageError(str(e)) from e
            else:
                text = new.text.replace("\r\n", "\n").strip() + "\n"
                if old and old.text.strip() and not new.whole:
                    text = f"{old.text.rstrip()}\n\n{text}"
            written = await book.write(name, text, old.version if old else "", by_model=True)
            version = await book.commit_held(f"{'Edit' if old else 'Add'} {written.name}", "", new.by)
        return {"name": written.name, "characters": len(written.text), "version": version or None}

    @app.get("/api/search", tags=["pages"], summary="Find pages with all of these words")
    async def search(shows: Shows, q: str = Query("", max_length=200, description="Empty: all pages, without lines")):
        hidden = set() if shows else book.private()
        if not q:
            return [{"name": name, "lines": [], "more": 0} for name in book.names() if same(name) not in hidden]
        return await asyncio.to_thread(book.search, q, without=hidden)

    # ------------------------------------------------------------------ speech

    @app.post("/api/transcribe", tags=["speech"], summary="Speech to text, to write it into a page")
    async def transcribe(audio: UploadFile = File(description="WAV, MP3, FLAC or OGG"),
                         tidy: bool = Form(False, description="Leave out what isn't meant to be written: um, uh, and words that were said twice while looking for the next one")):
        """With Chatterbox or Qwen TTS, whichever is loaded. It stays on this machine, and nothing is written into a page."""
        data = await audio.read(LONGEST_AUDIO + 1)
        if not data:
            raise HTTPException(400, "The recording is empty")
        if len(data) > LONGEST_AUDIO:
            raise HTTPException(413, "The recording is too long")
        text, language = await speech.transcribe(audio.filename or "speech.wav", data)
        return {"text": tidied(text, language) if tidy else text, "language": language}

    # ------------------------------------------------------------------ history

    @app.get("/api/history", tags=["history"], summary="The versions, the newest first")
    async def history(shows: Shows, page: str | None = Query(None, description="Only those in which this page was changed"), skip: int = Query(0, ge=0), most: int = Query(100, ge=1, le=500)):
        """``model`` says which model did it; null if it was a person. ``pages`` are the pages that were changed, called what they were then."""
        may_look_back(shows)
        return await book.history(page and (book.find(page) or page), most, skip)

    @app.get("/api/history/{version}", tags=["history"], summary="What is different in a version")
    async def version(version: str, shows: Shows, page: str | None = Query(None, description="Also gives `text`: this page as it was then")):
        may_look_back(shows)
        found = await book.version(version)
        return found if page is None else found | {"text": await book.text_at(version, page)}

    @app.post("/api/history/{version}/undo", tags=["history"], summary="Take back what was changed in a version")
    async def undo(version: str, shows: Shows):
        """What was changed since then stays. If that isn't possible, because it was in the same lines, nothing happens, and the answer is 409."""
        may_look_back(shows)
        runs.must_be_idle(KEY)
        made = await book.undo(version)
        for entry in chat.entries:
            if entry.get("version") == version:
                entry["undone"] = True
                chat.add("user", "I took back what you did there", note=True)
                chat.save()
                break
        return await book.version(made)

    @app.post("/api/pages/{name}/restore", tags=["history"], summary="Make a page what it was in an earlier version")
    async def restore(name: str, what: Restore, shows: Shows):
        """That is a new version, so nothing is lost."""
        may_look_back(shows)
        runs.must_be_idle(KEY)
        return shown(await book.restore(name, what.version, what.name or name), shows)

    # ------------------------------------------------------------------ work

    @app.get("/api/chat", tags=["work"], summary="What was asked for, and what is being done")
    async def get_chat(shows: Shows):
        """``version`` of an answer is the one in the history with what it changed, and ``pages`` are the pages."""
        return talk(shows)

    @app.patch("/api/chat", tags=["work"], summary="Choose who does the work")
    async def change_settings(new: ChangeSettings, shows: Shows):
        try:
            chat.settings = chat.settings.changed(new.settings)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        chat.save()
        return talk(shows)

    @app.delete("/api/chat", tags=["work"], summary="Forget what was said")
    async def clear(shows: Shows):
        """The pages stay as they are."""
        runs.must_be_idle(KEY)
        chat.clear()
        return talk(shows)

    @app.post("/api/run", tags=["work"], status_code=202, summary="Ask for something to be written, changed or looked up")
    async def run(shows: Shows, largest: Largest, prompt: str = Form(..., min_length=1, max_length=20_000, description="What to do"),
                  page: str = Form("", description="The page that it is about, unless the prompt says something else"),
                  selection: str = Form("", max_length=100_000, description="The part of that page that it is about"),
                  files: list[UploadFile] = File([], description="Up to 8 files to go by: pictures, PDFs and text files of any kind")):
        """The work goes on by itself: ask for the chat to follow it."""
        if not prompt.strip():
            raise HTTPException(422, "Write what you want")
        runs.must_be_idle(KEY)
        given = await read_uploads(files, chat.settings.sees, largest=largest)
        runs.ask(KEY, chat, prompt.strip(), given, NotebookJob(book, chat, prompt.strip(), page, selection))
        return talk(shows)

    @app.post("/api/stop", tags=["work"], summary="Stop the work. What was written so far stays")
    async def stop(shows: Shows):
        await runs.stop(KEY)
        return talk(shows)

    @app.get("/api/images/{name}", tags=["work"], response_class=FileResponse, responses=JPEG, summary="A picture in the chat")
    async def picture(name: str):
        return FileResponse(chat.image(name), media_type="image/jpeg", headers=FOREVER)

    return app
