"""A game's versions, which are commits in a Git repository.

The agent can change every file of the game, but not this repository: it is next to the folder with the game, and the agent only sees it
to read. Otherwise it could leave settings in there, or hooks, that would run in this service. Nothing here uses what the game's folder says
about Git, except which files to ignore."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any

IDENTITY = {f"GIT_{who}_{what}": value for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "AI Studio"), ("EMAIL", "ai-studio@localhost"))}
OPTIONS = {"safe.directory": "*", "core.autocrlf": "false", "core.hooksPath": os.devnull, "core.fsmonitor": "false", "diff.ignoreSubmodules": "all",
           "gc.autoDetach": "false", "commit.gpgSign": "false", "core.quotePath": "false"}


class HistoryError(Exception):
    pass


class Nested(HistoryError):
    """A part of the game is a repository of its own, whose files wouldn't be in the versions."""


class History:
    def __init__(self, folder: Path):
        self.project, self.repository = folder / "project", folder / "history.git"
        self.lock = asyncio.Lock()
        self._seen: tuple[str, list[dict[str, Any]]] | None = None

    async def _run(self, *command: str, data: bytes = b"", index: str = "", cwd: Path | None = None) -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # of whoever started this
        env |= IDENTITY | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
        if index:
            env["GIT_INDEX_FILE"] = str(self.repository.resolve() / index)
        options = [part for name, value in OPTIONS.items() for part in ("-c", f"{name}={value}")]
        process = await asyncio.create_subprocess_exec("git", *options, *command, cwd=cwd or self.project, env=env,
                                                       stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, problem = await process.communicate(data)
        if process.returncode:
            raise HistoryError(f"Git: {problem.decode('utf-8', 'replace').strip()[-500:]}")
        return out

    async def _git(self, *command: str, data: bytes = b"", index: str = "") -> bytes:
        return await self._run(f"--git-dir={self.repository.resolve()}", f"--work-tree={self.project.resolve()}", *command, data=data, index=index)

    async def _name(self, what: str) -> str:
        try:
            return (await self._git("rev-parse", "--verify", "--quiet", what)).decode().strip()
        except HistoryError:
            return ""

    async def create(self, title: str) -> None:
        """For a folder that already has the files of the first version."""
        await self._run("init", "--quiet", "--bare", "--initial-branch=main", self.repository.name, cwd=self.repository.parent)
        await self._git("config", "core.bare", "false")
        (self.project / ".git").write_text(f"gitdir: ../{self.repository.name}\n", "utf-8")  # so that the agent, and you, can look at the history
        async with self.lock:
            await self._commit(title)

    # ------------------------------------------------------------------ the game as it is now

    def _nested(self) -> str | None:
        """A folder in the game that is a repository of its own."""
        for path, folders, files in os.walk(self.project):
            if Path(path) != self.project and (".git" in folders or ".git" in files):
                return Path(path).relative_to(self.project).as_posix()
            folders[:] = [f for f in folders if f not in (".git", ".godot")]
        return None

    async def _tree(self) -> str:
        if nested := await asyncio.to_thread(self._nested):
            raise Nested(f"{nested} has a Git repository of its own. Delete {nested}/.git, so that its files belong to the game")
        await self._git("add", "--all", index="now.index")
        return (await self._git("write-tree", index="now.index")).decode().strip()

    async def tree(self) -> str:
        """Git's name for the files as they are now: the same for the same files."""
        async with self.lock:
            return await self._tree()

    async def saved_tree(self) -> str:
        """The same for the newest version."""
        return await self._name("HEAD^{tree}")

    # ------------------------------------------------------------------ versions

    async def _commit(self, title: str) -> str | None:
        tree, head = await self._tree(), await self._name("HEAD")
        if head and tree == await self.saved_tree():
            return None
        title, text = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", title).split()), ""
        if len(title) > 72:
            title, text = title[:71].rstrip() + "…", f"\n\n{title}"
        commit = (await self._git("commit-tree", tree, *(["-p", head] if head else []), "-F", "-", data=f"{title}{text}\n".encode())).decode().strip()
        await self._git("update-ref", "HEAD", commit)
        # What "git status" compares with
        shutil.copyfile(self.repository / "now.index", self.repository / "index.new")
        os.replace(self.repository / "index.new", self.repository / "index")
        await self._git("gc", "--auto", "--quiet")
        return commit

    async def save(self, title: str) -> str | None:
        """A version of the game as it is now. None: nothing is different from the newest one."""
        async with self.lock:
            return await self._commit(title)

    async def restore(self, version: dict[str, Any]) -> str | None:
        """Makes the files what they were in a version, and a new version of that. What isn't saved becomes a version before."""
        async with self.lock:
            await self._commit("Before going back")
            await self._git("read-tree", "--reset", "-u", version["id"], index="now.index")
            return await self._commit(f"Back to: {version['title']}")

    async def versions(self) -> list[dict[str, Any]]:
        """The newest first."""
        head = await self._name("HEAD")
        if not head:
            return []
        if self._seen is None or self._seen[0] != head:
            log = (await self._git("log", "--first-parent", "--format=%H%x1f%T%x1f%ct%x1f%s%x1f%b%x1e", "-n", "1000")).decode("utf-8", "replace")
            rows = [r.strip("\n").split("\x1f") for r in log.split("\x1e") if r.strip()]
            self._seen = head, [{"id": r[0], "tree": r[1], "time": int(r[2]), "title": r[3], "text": r[4].strip()} for r in rows]
        return self._seen[1]

    async def archive(self, tree: str, file: Path, kind: str = "tar", folder: str = "") -> None:
        """All files of a version in one."""
        await self._git("archive", f"--format={kind}", f"--output={file.resolve()}", *([f"--prefix={folder}/"] if folder else []), tree)
