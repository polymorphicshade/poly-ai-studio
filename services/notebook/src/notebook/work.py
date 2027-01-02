"""What a model can do in the notebook, and what it is told about it."""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from studio_common.agent import Report, ToolError, text, tool
from studio_common.chats import Chat
from studio_common.runs import Job, finished

from .links import same
from .pages import Notebook, Page, PageError, clean

MOST_SHOWN = 60_000  # characters of a page at once
MOST_NAMES = 500     # pages in the list

SYSTEM = """You work in someone's notebook: pages in Markdown that link to each other. You write, rearrange, format, correct, summarize and look things up, through tools. The user sees the pages next to this conversation, and may write in them at the same time.

How to work:
- "The page", "this" and "here" mean the page that is open. <open_page> has it as it is now. If there is a <selection>, the request is about that part of it, and the rest stays as it is.
- If the user wants something written or changed, do it in the pages with the tools. Don't write it into your answer. If they only ask a question, answer it, and change nothing.
- Change only what was asked for. Keep the user's words, facts, links and style where they aren't what should change. Never drop content without being asked: when you rearrange or format, everything has to be there afterwards.
- For a small change, use edit_page. Use write_page for a new page, or when most of a page changes; it needs the whole text, without gaps or "as before".
- Don't invent facts about the user, dates or figures. Leave a clearly marked gap instead, such as "(date?)".
- Work that belongs into another page goes there. Look at list_pages and search first: there may be a page for it already. Make new pages only if the user wants them, or if it is clearly better.
- The user can keep pages from you. You can't see or change them. Never try to get at what is in them in another way.
- If something is open, choose what suits the page and mention it at the end. Don't ask questions: nobody can answer before you are done.
- When it is done, answer in one to three sentences: what is different now. Write in the user's language, and the pages in theirs.

Markdown here:
- Headings, lists, tasks (- [ ] and - [x]), tables, quotes, code blocks with their language, footnotes, and formulas between dollar signs. A single line break stays one. HTML is shown as text, so don't use it.
- [[Page name]] links to a page, [[Page name#Heading]] to a part of it, and [[Page name|other words]] shows other words. A link to a page that doesn't exist yet is fine: a click makes it.
- The name of a page is shown above it. It is also the name of its file, so it can't have / \\ : * ? " < > | # ^ [ ] in it."""

NAME = {"type": "string", "description": "The page's name"}
TOOLS = [
    tool("read_page", "Gives you a page as it is now.", {"name": NAME, "from_line": {"type": "integer", "description": "For the rest of a long page"}}, ["name"]),
    tool("edit_page", "Replaces parts of a page. All of the changes are made, or none.", {
        "name": NAME,
        "changes": {"type": "array", "items": {"type": "object", "properties": {
            "old": {"type": "string", "description": "What is there now, exactly as it is written, with so much around it that it is there only once. Empty: the new text goes to the end of the page"},
            "new": {"type": "string", "description": "What should be there instead. Empty takes it away"},
            "everywhere": {"type": "boolean", "description": "true: replaces it wherever it is"}}, "required": ["old", "new"]}}}),
    tool("write_page", "Writes a whole page: a new one, or one that you have read, in place of what was in it.", {"name": NAME, "text": {"type": "string", "description": "All of it, in Markdown, without the page's name at the top"}}),
    tool("list_pages", "Lists all pages."),
    tool("search", "Finds pages that have all of these words, and shows the lines with them.", {"words": {"type": "string"}}),
    tool("rename_page", "Gives a page another name. Links to it are changed, too.", {"name": NAME, "new_name": {"type": "string"}}),
    tool("delete_page", "Deletes a page. Only if the user wants that, or if you have moved all of it somewhere else because you were asked to.", {"name": NAME}),
]


def numbered(page: Page, start: int = 1) -> str:
    """As much of a page as there is room for."""
    lines = page.text.split("\n")
    out, size = [], 0
    for i, line in enumerate(lines[start - 1:], start):
        size += len(line) + 1
        if size > MOST_SHOWN and out:
            return "\n".join(out) + f"\n(… {len(lines) - i + 1} more lines. Use read_page with from_line {i} for them)"
        out.append(line[:MOST_SHOWN])
    return "\n".join(out)


def difference(old: str, new: str) -> str:
    """In a few words."""
    more = less = 0
    for line in difflib.unified_diff(old.split("\n"), new.split("\n"), n=0, lineterm=""):
        if line.startswith("+") and not line.startswith("+++"):
            more += 1
        elif line.startswith("-") and not line.startswith("---"):
            less += 1
    return ", ".join(f"{n} {'line' if n == 1 else 'lines'} {what}" for n, what in ((more, "written"), (less, "taken away")) if n)


def changed(now: str, changes: Any) -> str:
    """A text with parts of it replaced."""
    if isinstance(changes, str):  # some models put JSON into a text
        try:
            changes = json.loads(changes)
        except ValueError as e:
            raise ToolError("changes has to be a list, not a text") from e
    if isinstance(changes, dict):
        changes = [changes]
    if not isinstance(changes, list) or not changes:
        raise ToolError('changes has to be a list like [{"old": "…", "new": "…"}]')
    for i, change in enumerate(changes, 1):
        old, new = (change.get("old"), change.get("new")) if isinstance(change, dict) else (None, None)
        if not isinstance(old, str) or not isinstance(new, str):
            raise ToolError(f"Change {i} needs old and new. Nothing was changed")
        old, new = old.replace("\r\n", "\n"), new.replace("\r\n", "\n")
        if not old:
            now = f"{now.rstrip()}\n\n{new.strip()}\n" if now.strip() else new
            continue
        times = now.count(old)
        if not times:
            raise ToolError(f"What change {i} looks for isn't in the page: {old[:200]!r}. It has to be exactly as it is written there. Nothing was changed")
        if times > 1 and not change.get("everywhere"):
            raise ToolError(f"What change {i} looks for is there {times} times: {old[:200]!r}. Give more of what is around it, or everywhere. Nothing was changed")
        now = now.replace(old, new)
    return now


class NotebookJob(Job):
    def __init__(self, book: Notebook, chat: Chat, prompt: str, open_page: str = "", selection: str = ""):
        self.book, self.chat, self.prompt, self.open, self.selection = book, chat, prompt, open_page, selection
        self.read: dict[str, str] = {}      # pages that the model has seen: their versions
        self.names: dict[str, str] = {}     # pages that have another name now
        self.pages: list[str] = []          # that were changed

    async def begin(self):
        await self.book.keep()
        known = [text(f"<pages>\n{self._list()}\n</pages>")]
        try:
            page = self.book.read(self.open) if self.open else None
        except PageError:
            page = None
        if page and self.book.is_private(page.name):
            known.append(text(f"The user keeps the page that is open from you: {page.name}. You don't know what is in it, and can't change it. If the request is about it, say so."))
        elif page:
            self._saw(page)
            known.append(text(f"<open_page name={json.dumps(page.name, ensure_ascii=False)}>\n{numbered(page) or '(It is empty.)'}\n</open_page>"))
            if self.selection.strip():
                known.append(text(f"<selection>\n{self.selection}\n</selection>"))
        else:
            known.append(text("No page is open."))
        return SYSTEM, TOOLS, known

    def _list(self) -> str:
        hidden = self.book.private()
        names = [n for n in self.book.names() if same(n) not in hidden]
        return "\n".join(f"- {n}" for n in names[:MOST_NAMES]) + (f"\n(… and {len(names) - MOST_NAMES} more: use search)" if len(names) > MOST_NAMES else "") if names else "There are none yet."

    def _saw(self, page: Page) -> None:
        self.read[same(page.name)] = page.version

    def _touched(self, name: str) -> None:
        if name not in self.pages:
            self.pages.append(name)

    async def use(self, name: str, given: dict[str, Any], report: Report):
        page = str(given.get("name") or "").strip()
        page = re.sub(r"^\[\[(.*)\]\]$", r"\1", page).removesuffix(".md")
        if name in ("read_page", "edit_page", "write_page", "rename_page", "delete_page") and not page:
            raise ToolError("name is missing")
        if page and self.book.is_private(page):
            raise ToolError(f"The user keeps {page} from you. You can't see or change it")
        try:
            match name:
                case "read_page":
                    report(doing=f"Read {page}")
                    found, start = self.book.read(page), given.get("from_line")
                    self._saw(found)
                    report(step={"kind": "do", "text": f"Read {found.name}", "ok": True})
                    return numbered(found, max(1, start) if isinstance(start, int) else 1) or "It is empty."
                case "list_pages":
                    return self._list()
                case "search":
                    words = str(given.get("words") or "")
                    report(doing=f"Search for {words[:60]}")
                    found = self.book.search(words, 30, self.book.private())
                    report(step={"kind": "do", "text": f"Search for {words[:60]}", "output": ", ".join(f["name"] for f in found) or "Nothing found", "ok": True})
                    return "\n".join(f"{f['name']}\n" + "\n".join(f"  {row['line']}: {row['text']}" for row in f["lines"]) + (f"\n  … and {f['more']} more lines" if f["more"] else "") for f in found) or "Nothing was found."
                case "write_page" | "edit_page":
                    return await self._write(name, page, given, report)
                case "rename_page":
                    new = str(given.get("new_name") or "").removesuffix(".md")
                    was = self.book.read(page)
                    report(doing=f"Rename {was.name}")
                    now, others = await finished(self.book.rename(was.name, new, by_model=True))
                    known = [n for n in (was.name, *others) if self.read.pop(same(n), None)]
                    for n in known:  # only its name and links are different
                        self._saw(now if n == was.name else self.book.read(n))
                    self.names = {k: now.name if v == was.name else v for k, v in self.names.items()} | {was.name: now.name}
                    self.pages = [now.name if n == was.name else n for n in self.pages]
                    for n in (now.name, *others):
                        self._touched(n)
                    report(step={"kind": "do", "text": f"Rename {was.name} to {now.name}", "output": f"Links changed in {', '.join(others)}" if others else "", "ok": True})
                    hidden = self.book.private()
                    others = [n for n in others if same(n) not in hidden]
                    return "Done." + (f" The links to it were changed in {', '.join(others)}." if others else "")
                case "delete_page":
                    was = self.book.read(page)
                    self._must_have_seen(was, "Read it before you delete it")
                    report(doing=f"Delete {was.name}")
                    await finished(self.book.delete(was.name, by_model=True))
                    self._touched(was.name)
                    report(step={"kind": "do", "text": f"Delete {was.name}", "ok": True})
                    return "Done."
        except PageError as e:
            raise ToolError(str(e)) from e
        raise ToolError(f"There is no tool called {name}")

    def _must_have_seen(self, page: Page, otherwise: str) -> None:
        seen = self.read.get(same(page.name))
        if seen is None:
            raise ToolError(f"There is a page called {page.name} that you haven't seen. {otherwise}")
        if seen != page.version:
            raise ToolError(f"{page.name} was changed since you have read it. Read it again, and go on from there")

    async def _write(self, name: str, page: str, given: dict[str, Any], report: Report) -> str:
        found = self.book.find(page)
        old = self.book.read(found) if found else None
        if name == "edit_page":
            if old is None:
                raise ToolError(f"There is no page called {page}")
            self._must_have_seen(old, "Read it before you change it")
            new = changed(old.text, given.get("changes"))
        else:
            if not isinstance(given.get("text"), str):
                raise ToolError("text is missing")
            new = given["text"].replace("\r\n", "\n").rstrip() + "\n"
            if old:
                self._must_have_seen(old, "Read it before you replace what is in it, or choose another name")
        title = f"Edit {old.name}" if old else f"Write {clean(page)}"
        report(doing=title)
        if old and old.text == new:
            raise ToolError("Nothing would be different")
        written = await finished(self.book.write(page, new, old.version if old else "", by_model=True))
        self._saw(written)
        self._touched(written.name)
        report(step={"kind": "do", "text": title, "output": difference(old.text if old else "", new), "ok": True})
        return "Done."

    async def end(self, entry: dict[str, Any]) -> None:
        line = self.prompt.strip().split("\n")[0]
        made = await self.book.commit_held(line, f"{self.prompt.strip()}\n\nDone by {self.chat.settings.who}", self.chat.settings.who)
        if made:
            entry["version"], entry["pages"] = made, self.pages
            if self.names:
                entry["renamed"] = self.names
