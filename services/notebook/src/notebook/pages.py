"""The pages: a folder of Markdown files that is a Git repository. People can use it with any other program, too.

What somebody writes is in its file at once, and becomes a commit when there was a pause. What a model does for a request is one commit."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .links import links, renamed, same

MOST_PAGES = 5000
MOST_TEXT = 2_000_000   # characters of a page
MOST_NAME = 100         # characters
MOST_DIFF = 200_000     # characters that are shown
MESSAGE = 20_000        # characters
QUIET, LONGEST = 120, 900  # seconds without a change, and since the first one, after which what was written becomes a commit

EMPTY = hashlib.sha256(b"").hexdigest()[:16]  # the version of every page without anything in it
MODEL = "model@localhost"  # says in a commit that a model did it
HEX = re.compile(r"[0-9a-f]{7,64}")
FORBIDDEN = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|#^\[\]]')
RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)  # Windows can't have such files

WELCOME = """# Welcome

This is a page of your notebook. It is written in **Markdown**, and saved while you write.

- **Edit**, **Split** and **View** at the top choose whether you see the text, the finished page, or both.
- The **+** adds a page. Link to one with two square brackets: [[Ideas]]. That page doesn't exist yet, so a click makes it.
- Ask the model on the right to write something, put it in order, or look something up in your pages. It works on the page that is open, unless you say something else. Select a part of the text first if you mean only that.
- **History** has every version of every page.
- The **shield** at the top keeps a page from models: use it for passwords, keys and whatever else is nobody's business.

| Write | to get |
|---|---|
| `**bold**` | **bold** |
| `- [ ] task` | a task to tick off |
| `$a^2 + b^2$` | $a^2 + b^2$ |
"""


class PageError(Exception):
    """It can't be done. The message is for people."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class Changed(PageError):
    """Somebody has changed the page in the meantime."""

    def __init__(self, name: str):
        super().__init__(f"{name} was changed somewhere else in the meantime", 409)


@dataclass
class Page:
    name: str
    text: str
    version: str    # different whenever the file is
    updated: float


def clean(name: str) -> str:
    """A name as it can be that of a file."""
    name = " ".join(unicodedata.normalize("NFC", name).split())
    if not name:
        raise PageError("A page needs a name")
    if len(name) > MOST_NAME or len(name.encode()) > 240:
        raise PageError("This name is too long")
    if found := FORBIDDEN.search(name):
        raise PageError(f"A page's name can't have {found[0]} in it")
    if name[0] == "." or name[-1] == "." or RESERVED.fullmatch(name):
        raise PageError(f"A page can't be called {name}")
    return name


def _version(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def _decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:  # from another program
        text = data.decode("cp1252", "replace")
    return text.replace("\r\n", "\n")


def _name_of(file: str) -> str | None:
    """Which page a file in the repository is."""
    if "/" in file or not file.endswith(".md"):
        return None
    try:
        return file[:-3] if clean(file[:-3]) == file[:-3] else None
    except PageError:
        return None


def _changes(listed: str) -> list[dict[str, str]]:
    """What Git's --name-status says, for people."""
    out = []
    for line in listed.splitlines():
        kind, *files = line.split("\t")
        if not files:
            continue
        name = _name_of(files[-1]) or files[-1]
        change = {"name": name, "change": {"A": "added", "D": "deleted", "R": "renamed", "C": "added"}.get(kind[:1], "changed")}
        if change["change"] == "renamed":
            change["before"] = _name_of(files[0]) or files[0]
        out.append(change)
    return out


def _title(changes: list[dict[str, str]]) -> str:
    kinds = {c["change"] for c in changes}
    if len(changes) == 1 and kinds == {"renamed"}:
        return f"Rename {changes[0]['before']} to {changes[0]['name']}"
    verb = {"added": "Add", "deleted": "Delete", "changed": "Edit"}.get(next(iter(kinds)), "Change") if len(kinds) == 1 else "Change"
    names = [c["name"] for c in changes]
    return f"{verb} {', '.join(names[:3])}" + (f" and {len(names) - 3} more" if len(names) > 3 else "")


class Notebook:
    def __init__(self, folder: Path):
        self.folder = folder
        self.lock = asyncio.Lock()     # one after the other: files and commits have to fit together
        self.held: set[str] = set()    # files that a model has changed, until its work is a commit
        self._first = self._last = 0.0  # when somebody wrote what isn't a commit yet
        self._seen: dict[str, tuple[tuple[int, int], str, list[str]]] = {}  # file: when and how large, its version, its links
        self._private_file = folder.parent / "private.json"  # not in the repository, which may be pushed somewhere
        try:
            # An error here stops the service: without this list, models could read what they must not.
            self._private: dict[str, str] = json.loads(self._private_file.read_text("utf-8"))  # page: its version when it was seen last
        except FileNotFoundError:
            self._private = {}

    # ------------------------------------------------------------------ Git

    async def _git(self, *command: str, data: bytes = b"", by: str = "") -> str:
        return (await self._run(*command, data=data, by=by)).decode("utf-8", "replace")

    async def _run(self, *command: str, data: bytes = b"", by: str = "") -> bytes:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # of whoever started this
        options = ("-c", "safe.directory=*", "-c", "core.autocrlf=false", "-c", "core.quotePath=false", "-c", f"core.hooksPath={os.devnull}", "-c", "gc.autoDetach=false", "-c", "commit.gpgSign=false")
        author = re.sub(r"[<>\x00-\x1f]", " ", by).strip()[:100]
        who = {"GIT_AUTHOR_NAME": author or "AI Studio", "GIT_AUTHOR_EMAIL": MODEL if author else "ai-studio@localhost", "GIT_COMMITTER_NAME": "AI Studio", "GIT_COMMITTER_EMAIL": "ai-studio@localhost"}
        process = await asyncio.create_subprocess_exec(
            "git", *options, *command, cwd=self.folder, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=env | who | {"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"})
        out, problem = await process.communicate(data)
        if process.returncode:
            raise PageError(f"Git: {problem.decode('utf-8', 'replace').strip()[-500:]}", 500)
        return out

    async def open(self) -> None:
        """Makes the repository if there is none. What was changed while this wasn't running becomes a commit."""
        self.folder.mkdir(parents=True, exist_ok=True)
        async with self.lock:
            left = self.folder / ".git" / "index.lock"  # from a power cut: Git would refuse everything
            if left.exists() and time.time() - left.stat().st_mtime > 60:
                left.unlink()
            await self._git("init", "--quiet", "--initial-branch=main")  # does nothing to one that is there
            is_new = not (await self._git("for-each-ref", "--count=1")).strip()
            if is_new:
                ignored = self.folder / ".gitignore"
                if not ignored.exists():
                    ignored.write_text(".part\n.DS_Store\nThumbs.db\n", "utf-8")
                if not self.names():
                    self._store("Welcome.md", WELCOME)
            await self._commit("Begin the notebook" if is_new else "")

    async def keep(self, patient: bool = False) -> None:
        """Makes a commit of what was written. ``patient``: only if there was a pause, or it has waited for long."""
        now = time.monotonic()
        if patient and (not self._first or now - self._last < QUIET and now - self._first < LONGEST):
            return
        async with self.lock:
            await self._commit()

    async def _commit(self, title: str = "", text: str = "", by: str = "") -> str:
        """Everything that is different, except for what a model is working on. Returns the commit, or nothing if nothing is different."""
        await self._git("add", "-A", "--", ".", *(f":(exclude,literal){file}" for file in sorted(self.held)))
        changes = _changes(await self._git("diff", "--cached", "--name-status", "-M"))
        self._first = 0.0
        if not changes:
            return ""
        title = " ".join((title or _title(changes)).split())
        if len(title) > 72:
            text = f"{title}\n\n{text}"
            title = title[:71].rstrip() + "…"
        message = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", f"{title}\n\n{text}".replace("\r\n", "\n"))[:MESSAGE]
        await self._git("commit", "--quiet", "--cleanup=whitespace", "-F", "-", data=message.encode(), by=by)
        made = (await self._git("rev-parse", "HEAD")).strip()
        await self._git("gc", "--auto", "--quiet")
        return made

    async def commit_held(self, title: str, text: str, by: str) -> str:
        """What a model did becomes a commit of its own. What people wrote in other pages meanwhile comes before it."""
        async with self.lock:
            await self._commit()
            self.held.clear()
            return await self._commit(title, text, by)

    # ------------------------------------------------------------------ pages

    def names(self) -> list[str]:
        """Sorted as people do."""
        found = [name for f in self.folder.iterdir() if (name := _name_of(f.name)) and f.is_file() and not f.is_symlink()]
        return sorted(found, key=lambda n: [(0, int(part), "") if part.isdecimal() else (1, 0, part) for part in re.split(r"(\d+)", n.casefold()) if part])

    def find(self, name: str) -> str | None:
        """The page's name as it is written."""
        names = self.names()
        return name if name in names else next((n for n in names if same(n) == same(name)), None)

    def read(self, name: str) -> Page:
        found = self.find(name)
        if found is None:
            raise PageError(f"There is no page called {name}", 404)
        return self._load(found)

    def _load(self, name: str) -> Page:
        """``name`` is one of names()."""
        file = self.folder / f"{name}.md"
        try:
            data = file.read_bytes()
            return Page(name, _decode(data), _version(data), file.stat().st_mtime)
        except FileNotFoundError as e:
            raise PageError(f"There is no page called {name}", 404) from e

    def _known(self, name: str) -> tuple[str, list[str]]:
        """The version of a page and its links, read again only if the file is another one."""
        file = self.folder / f"{name}.md"
        stat = file.stat()
        mark = stat.st_mtime_ns, stat.st_size
        if (seen := self._seen.get(name)) and seen[0] == mark:
            return seen[1], seen[2]
        data = file.read_bytes()
        self._seen[name] = mark, _version(data), links(_decode(data))
        return self._seen[name][1:]

    def list(self) -> list[dict[str, Any]]:
        out = []
        for name in self.names():
            try:
                out.append({"name": name, "version": self._known(name)[0], "updated": (self.folder / f"{name}.md").stat().st_mtime})
            except FileNotFoundError:  # just now
                pass
        return out

    def linked_from(self, name: str) -> list[str]:
        out = []
        for other in self.names():
            try:
                if other != name and same(name) in map(same, self._known(other)[1]):
                    out.append(other)
            except FileNotFoundError:
                pass
        return out

    def search(self, words: str, most: int = 100, without: Collection[str] = ()) -> list[dict[str, Any]]:
        """Pages with all of the words, those first that have them in their name, with the first lines that have one. ``without``: private()."""
        wanted = words.casefold().split()
        found: list[tuple[int, dict[str, Any]]] = []
        for name in self.names() if wanted else []:
            if same(name) in without:
                continue
            try:
                text = self._load(name).text
            except PageError:
                continue
            both = f"{name}\n{text}".casefold()
            if not all(word in both for word in wanted):
                continue
            lines = [{"line": i, "text": line.strip()[:300]} for i, line in enumerate(text.split("\n"), 1) if any(word in line.casefold() for word in wanted)]
            found.append((0 if all(word in name.casefold() for word in wanted) else 1, {"name": name, "lines": lines[:5], "more": max(0, len(lines) - 5)}))
        return [row for _, row in sorted(found, key=lambda f: f[0])][:most]

    # ------------------------------------------------------------------ pages that are kept from models

    def private(self) -> set[str]:
        """The pages that no model may see, as same() has their names. A deleted one stays here, because it can come back. One that got another name
        in another program is known by what is in it."""
        if not self._private:
            return set()
        there = {same(name): name for name in self.names()}
        now: dict[str, str] = {}
        for name, version in self._private.items():
            found = there.get(same(name))
            try:
                now[found or name] = self._known(found)[0] if found else version
                if not found and version != EMPTY:
                    now |= {other: version for other in there.values() if self._known(other)[0] == version}
            except FileNotFoundError:  # just now
                now[name] = version
        self._keep_private(now)
        return {same(name) for name in now}

    def is_private(self, name: str) -> bool:
        return same(name) in self.private()

    def _keep_private(self, now: dict[str, str]) -> None:
        if now == self._private:
            return
        part = self._private_file.with_suffix(".part")
        part.write_text(json.dumps(now, ensure_ascii=False, indent=1), "utf-8")
        os.replace(part, self._private_file)
        self._private = now

    async def set_private(self, name: str, private: bool) -> Page:
        async with self.lock:
            page = self.read(name)
            self.private()
            # Not private any more: then neither is a deleted one that it would be taken for.
            others = {n: v for n, v in self._private.items() if same(n) != same(page.name) and (private or v != page.version or self.find(n))}
            self._keep_private(others | ({page.name: page.version} if private else {}))
            return page

    def _also_private(self, name: str, other: str) -> None:
        """What was in one of them is in the other now, or will be."""
        if self.is_private(name) and not self.is_private(other):
            self._keep_private(self._private | {other: ""})

    def _store(self, file: str, text: str) -> None:
        """The whole file or nothing."""
        part = self.folder / ".part"
        part.write_text(text, "utf-8", newline="\n")
        os.replace(part, self.folder / file)

    async def write(self, name: str, text: str, base: str, by_model: bool = False) -> Page:
        """``base``: the version that it was made from. Nothing: the page is new."""
        name, text = clean(name), text.replace("\r\n", "\n").encode("utf-8", "replace").decode()  # half characters can't be stored
        if len(text) > MOST_TEXT:
            raise PageError(f"A page can have {MOST_TEXT:,} characters at most")
        async with self.lock:
            there = self.find(name)
            if there is None and base:
                raise PageError(f"{name} was deleted or renamed in the meantime", 404)
            if there is not None and not base:
                raise PageError(f"There is a page called {there} already", 409)
            if there is None and len(self.names()) >= MOST_PAGES:
                raise PageError(f"There can be {MOST_PAGES} pages at most")
            name = there or name
            if there and (now := self._load(name)).version != base:
                if now.text != text:
                    raise Changed(name)
                return now  # the same change: it arrived, but the answer to it didn't
            if not there or now.text != text:
                self._store(f"{name}.md", text)
                self._written(by_model, f"{name}.md")
            return self.read(name)

    def _written(self, by_model: bool, *files: str) -> None:
        if by_model:
            self.held.update(files)
        else:
            self._last = time.monotonic()
            self._first = self._first or self._last

    async def rename(self, name: str, new: str, by_model: bool = False) -> tuple[Page, list[str]]:
        """Links to it follow. Returns the page, and the others that were changed."""
        new = clean(new)
        async with self.lock:
            page = self.read(name)
            if (other := self.find(new)) and other != page.name:
                raise PageError(f"There is a page called {other} already", 409)
            if new == page.name:
                return page, []
            if not by_model:
                await self._commit()
            if self.is_private(page.name):  # before there is such a file
                self._keep_private({n: v for n, v in self._private.items() if same(n) != same(page.name)} | {page.name: page.version, new: page.version})
            os.rename(self.folder / f"{page.name}.md", self.folder / f"{new}.md")
            changed = []
            for other in self.names():
                text = self._load(other).text
                if (better := renamed(text, page.name, new)) != text:
                    self._store(f"{other}.md", better)
                    changed.append(other)
            files = [f"{n}.md" for n in (page.name, new, *changed)]
            if by_model:
                self._written(True, *files)
            else:
                await self._commit(f"Rename {page.name} to {new}")
            if same(new) != same(page.name):  # a new page can have the old name
                self._keep_private({n: v for n, v in self._private.items() if same(n) != same(page.name)})
            return self.read(new), [n for n in changed if n != new]

    async def delete(self, name: str, by_model: bool = False) -> None:
        """It stays in the history."""
        async with self.lock:
            page = self.read(name)
            if not by_model:
                await self._commit()
            (self.folder / f"{page.name}.md").unlink()
            if by_model:
                self._written(True, f"{page.name}.md")
            else:
                await self._commit(f"Delete {page.name}")

    # ------------------------------------------------------------------ history

    async def _log(self, *options: str) -> list[dict[str, Any]]:
        out = await self._git("log", "--format=%x1e%H%x1f%at%x1f%an%x1f%ae%x1f%s%x1f%b%x1f", "--name-status", "-M", *options)
        rows = []
        for entry in out.split("\x1e")[1:]:
            version, when, who, mail, title, text, changes = entry.split("\x1f", 6)
            rows.append({"id": version, "time": int(when), "title": title, "text": text.strip(), "model": who if mail == MODEL else None, "pages": _changes(changes.strip("\n"))})
        return rows

    async def history(self, name: str | None = None, most: int = 200, skip: int = 0) -> list[dict[str, Any]]:
        """The newest first. Of a page: also from when it had another name."""
        some = ("-n", str(most), f"--skip={skip}")
        async with self.lock:
            await self._commit()
            return await self._log(*some) if name is None else await self._log(*some, "--follow", "--", f"{name}.md")

    async def _entry(self, version: str) -> dict[str, Any]:
        if not HEX.fullmatch(version):
            raise PageError("No such version", 404)
        try:
            return (await self._log("-n", "1", version, "--"))[0]
        except (PageError, IndexError) as e:
            raise PageError("No such version", 404) from e

    async def version(self, version: str) -> dict[str, Any]:
        """A commit, with what is different in it."""
        entry = await self._entry(version)
        diff = await self._git("show", "--format=", "--no-color", "--no-ext-diff", "-M", entry["id"], "--")
        return entry | {"diff": diff[:MOST_DIFF], "cut": len(diff) > MOST_DIFF}

    async def text_at(self, version: str, name: str) -> str:
        """A page as it was."""
        entry = await self._entry(version)
        try:
            return _decode(await self._run("cat-file", "blob", f"{entry['id']}:{clean(name)}.md"))
        except PageError as e:
            raise PageError(f"{name} isn't in this version", 404) from e

    async def restore(self, name: str, version: str, before: str) -> Page:
        """Makes a page what it was. ``before``: what it was called then. That is a new version, so nothing is lost."""
        text, entry = await self.text_at(version, before), await self._entry(version)
        async with self.lock:
            await self._commit()
            name = self.find(name) or clean(name)
            self._also_private(before, name)
            self._store(f"{name}.md", text)
            await self._commit(f"Bring back {name} as it was", f"Version {entry['id'][:10]}: {entry['title']}")
            return self.read(name)

    async def undo(self, version: str) -> str:
        """Takes back what a commit changed, and keeps what came after it. Returns the new commit."""
        entry = await self._entry(version)
        async with self.lock:
            await self._commit()
            if not (await self._git("rev-list", "--parents", "-n", "1", entry["id"])).split()[1:]:
                raise PageError("This is how the notebook began, and can't be taken back", 409)
            for change in entry["pages"]:
                if "before" in change:
                    self._also_private(change["name"], change["before"])
            try:
                await self._git("revert", "--no-commit", entry["id"])
            except PageError as e:
                await self._git("reset", "--quiet", "--hard", "HEAD")  # everything was a commit just now
                raise PageError("This can't be taken back by itself, because the same lines were changed again since then. Open the page's history and bring back an earlier version", 409) from e
            made = await self._commit(f"Undo: {entry['title']}", f"Version {entry['id'][:10]}")
            if not made:
                await self._git("reset", "--quiet", "--hard", "HEAD")
                raise PageError("This was taken back already", 409)
            return made
