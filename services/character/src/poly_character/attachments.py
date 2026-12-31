"""Files that people attach to their messages. Qwen Chat keeps them, and turns them into what a model can read. The chats here only name them."""

from __future__ import annotations

import asyncio
from pathlib import PurePath
from typing import Annotated, Any, Protocol, Sequence

from fastapi import APIRouter, File, HTTPException, Path, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import StringConstraints
from starlette.background import BackgroundTask

from .studio import Studio, StudioError

MOST_FILES = 20  # for a message
FILE_ID = r"^[0-9a-f]{32}(\.\w{1,8})?$"
PASSED_ON = ("content-type", "content-length", "content-range", "accept-ranges", "content-disposition", "cache-control", "x-content-type-options")

FileId = Annotated[str, StringConstraints(pattern=FILE_ID)]


class Trash(Protocol):
    """Where a store has the files that no message has any more, and that Qwen Chat still has to delete."""

    def trash(self) -> list[str]: ...
    def take_out(self, file_id: str) -> None: ...


class Attachments:
    def __init__(self, store: Trash, studio: Studio):
        self.store, self.studio = store, studio
        self._tidying: set[asyncio.Task] = set()

    async def keep(self, file_ids: Sequence[str]) -> list[dict[str, Any]]:
        """What to store with a message. The files stay from now on."""
        async def keep(file_id: str) -> dict[str, Any]:
            try:
                return await self.studio.keep(file_id)
            except StudioError as e:
                if e.status == 404:
                    raise HTTPException(400, f"No file {file_id}") from e
                raise

        files = list(await asyncio.gather(*map(keep, file_ids)))
        for file in files:
            self.store.take_out(file["id"])
        return files

    async def _empty_trash(self) -> None:
        """What can't be deleted now, because Qwen Chat isn't running, waits for the next time."""
        for file_id in self.store.trash():
            if await self.studio.delete_file(file_id):
                self.store.take_out(file_id)

    def tidy(self) -> None:
        """Deletes in the background what is no longer needed."""
        task = asyncio.create_task(self._empty_trash())
        self._tidying.add(task)
        task.add_done_callback(self._tidying.discard)

    async def close(self) -> None:
        for task in list(self._tidying):
            task.cancel()
            await asyncio.wait({task})

    def routes(self) -> APIRouter:
        """To upload a file, and to look at it."""
        router = APIRouter(tags=["attachments"])

        @router.post("/api/files", summary="Upload a file to attach to a message")
        async def upload(file: UploadFile = File(description="An image (JPEG, PNG, GIF, WebP, BMP), a video (MP4, WebM, MOV, MKV), a PDF or any text file (code, CSV, "
                                                             "Markdown, ...)")):
            """Qwen Chat keeps it. A file that isn't sent with a message is deleted after a day."""
            name = PurePath((file.filename or "file").replace("\\", "/")).name
            try:
                return await self.studio.upload(name, file.file, file.content_type or "application/octet-stream")
            except StudioError as e:
                if e.status in (400, 413, 415):
                    raise HTTPException(e.status, str(e).removeprefix("Qwen Chat: ")) from e
                raise

        @router.get("/api/files/{file_id}", summary="An attachment", response_class=StreamingResponse)
        async def get_file(request: Request, file_id: str = Path(pattern=FILE_ID)):
            response = await self.studio.open_file(file_id, {k: v for k, v in request.headers.items() if k in ("range", "if-range")} | {"accept-encoding": "identity"})
            if response.status_code == 404:
                await response.aclose()
                raise HTTPException(404, "No such file")
            return StreamingResponse(response.aiter_raw(), response.status_code, {k: v for k, v in response.headers.items() if k in PASSED_ON},
                                     background=BackgroundTask(response.aclose))

        return router
