"""A project's versions: its folder is a Git repository, and every version is a commit."""

from __future__ import annotations

import asyncio
import os
import re
from pathlib import Path
from typing import Any

MESSAGE = 60_000  # characters
IDENTITY = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "AI Studio"), ("EMAIL", "ai-studio@localhost"))}


class HistoryError(Exception):
    pass


class History:
    def __init__(self, folder: Path):
        self.folder = folder
        self._seen: tuple[str, list[dict[str, Any]]] | None = None

    async def _git(self, *command: str, data: bytes = b"") -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # of whoever started this
        options = ("-c", "safe.directory=*", "-c", "core.autocrlf=false", "-c", f"core.hooksPath={os.devnull}", "-c", "gc.autoDetach=false", "-c", "commit.gpgSign=false")
        process = await asyncio.create_subprocess_exec(
            "git", *options, *command, cwd=self.folder, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env | IDENTITY | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        out, problem = await process.communicate(data)
        if process.returncode:
            raise HistoryError(f"Git: {problem.decode('utf-8', 'replace').strip()[-500:]}")
        return out

    async def _head(self) -> str:
        """The newest commit; nothing if there is none yet."""
        try:
            return (await self._git("rev-parse", "--verify", "--quiet", "HEAD")).decode().strip()
        except HistoryError:
            return ""

    async def create(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        await self._git("init", "--quiet", "--initial-branch=main")
        # So that Git doesn't try to show or merge them as text
        await self.commit({".gitattributes": b"*.blend binary\n*.png binary\n"}, "New project", empty=True)

    async def commit(self, files: dict[str, bytes], title: str, text: str = "", empty: bool = False) -> str:
        """Only these files: something else may be in the folder. Returns the commit; if nothing is different, the one there was."""
        for name, content in files.items():
            (self.folder / name).write_bytes(content)
        await self._git("add", "--", *files)
        title = " ".join(title.split())
        if len(title) > 72:
            text = f"{title}\n\n{text}"
            title = title[:71].rstrip() + "…"
        message = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", f"{title}\n\n{text}".replace("\r\n", "\n"))[:MESSAGE]
        if empty or (await self._git("status", "--porcelain", "--", *files)).strip():
            await self._git("commit", "--quiet", "--cleanup=whitespace", "-F", "-", "--only", "--", *files, data=message.encode())
            await self._git("gc", "--auto", "--quiet")
        return await self._head()

    async def versions(self) -> list[dict[str, Any]]:
        """The newest first. Those that have a scene."""
        head = await self._head()
        if not head:
            return []
        if self._seen is None or self._seen[0] != head:
            log = (await self._git("log", "--format=%H%x1f%ct%x1f%s%x1f%b%x1e", "-n", "2000", "--", "scene.blend")).decode("utf-8", "replace")
            rows = [r.strip("\n").split("\x1f") for r in log.split("\x1e") if r.strip()]
            self._seen = head, [{"id": r[0], "time": int(r[1]), "title": r[2], "text": r[3].strip()} for r in rows]
        return self._seen[1]

    async def read(self, version: str, name: str) -> bytes | None:
        """A file as it was in a version. ``version`` has to come from versions()."""
        try:
            return await self._git("cat-file", "blob", f"{version}:{name}")
        except HistoryError:
            return None
