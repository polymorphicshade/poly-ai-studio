"""What a model can do in the browser: the same for the one in AI Studio's chat and for those of other programs, over MCP and REST."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from studio_common.agent import Report, ToolError, image, tool
from studio_common.attachments import AttachmentError, read_file

from .devtools import BrowserError
from .tabs import KEYS, Asks, Browser, Tab, address, question

MOST_WAIT = 60  # seconds
REF = {"type": "string", "description": "The number in brackets in front of it, as read_page gives it, such as 12 or f1e3"}
READS = {"read_page", "look", "list_tabs", "list_files", "read_file", "wait"}


def definitions(sees: bool = True) -> list[dict[str, Any]]:
    """``sees``: whether the model can see pictures."""
    out = [
        tool("open_page", "Opens the address of a web page. To search the web, open a search engine with the words in the address, such as https://duckduckgo.com/?q=words.", {
            "url": {"type": "string"}, "new_tab": {"type": "boolean", "description": "Leave the page that is open as it is, and use a new tab"}}, ["url"]),
        tool("read_page", "Reads the page that is open, as text. What can be used has a number in brackets in front.", {
            "find": {"type": "string", "description": "Only the lines with one of these words, and those around them. Good for long pages"},
            "from_line": {"type": "integer", "description": "Go on from this line, when a page was cut"}}, []),
        tool("click", "Clicks something. You are told what is new in the page after it.", {"ref": REF, "twice": {"type": "boolean", "description": "A double click"}}, ["ref"]),
        tool("write", "Writes into a field. Never for passwords and card numbers.", {
            "ref": REF, "text": {"type": "string"}, "enter": {"type": "boolean", "description": "Press Enter after it, as for a search"},
            "add": {"type": "boolean", "description": "Write behind what is there. Otherwise it is replaced"}}, ["ref", "text"]),
        tool("choose", "Chooses from a list.", {"ref": REF, "options": {"type": "array", "items": {"type": "string"}, "description": "As they are written in the list. Several only if the list allows that"}}),
        tool("press", "Presses a key.", {"key": {"type": "string", "description": f"{', '.join(KEYS)}, or one with Control+, Shift+ or Alt+ in front"}}),
        tool("point", "Moves the mouse to something without a click, for menus that open by themselves.", {"ref": REF}),
        tool("scroll", "Scrolls the page. read_page reads all of it in any case: this is for pages that load more at the end, and before look.", {
            "to": {"type": "string", "enum": ["down", "up"]}, "screens": {"type": "number", "description": "How far. 1 unless you say something else"}}, ["to"]),
        tool("go", "Goes back or forward, or loads the page again.", {"to": {"type": "string", "enum": ["back", "forward", "reload"]}}),
        tool("answer", "Answers the small window that a page shows with a question or a message.", {"yes": {"type": "boolean"}, "text": {"type": "string", "description": "If it asks for one"}}, ["yes"]),
        tool("wait", "Waits for something that takes a while.", {"text": {"type": "string", "description": "Until this is in the page"}, "seconds": {"type": "number", "description": f"At most, up to {MOST_WAIT}"}}, ["seconds"]),
        tool("list_tabs", "Lists the tabs with web pages."),
        tool("use_tab", "Goes to another tab, or closes one.", {"tab": {"type": "integer"}, "close": {"type": "boolean"}}, ["tab"]),
        tool("download", "Downloads what a link or a picture leads to, or the page itself, such as a PDF. Files that a click downloads arrive by themselves.", {"ref": REF}, []),
        tool("list_files", "Lists the files that were downloaded, or that the user has put there. The user gets them in AI Studio."),
        tool("read_file", "Reads one of these files: a text, a PDF or a picture.", {"name": {"type": "string"}}),
        tool("give_files", "Puts such files into a field for files, to send them to the page.", {"ref": REF, "names": {"type": "array", "items": {"type": "string"}}}),
    ]
    if sees:
        out[2:2] = [tool("look", "Shows you a picture of what can be seen of the page now. Use it when the text isn't enough, as for maps, charts and how something looks."),
                    tool("click_at", "Clicks a place in the last picture from look, for what has no number.", {"x": {"type": "number"}, "y": {"type": "number"}})]
    return out


class Tools:
    """It remembers which tab it works in."""

    def __init__(self, browser: Browser, most: int = 8000, sees: bool = True, keep: Callable[[bytes], str] | None = None):
        """``most``: characters of a page at once. ``keep``: stores a picture for the chat."""
        self.browser, self.most, self.sees, self.keep = browser, most, sees, keep
        self.tab: Tab | None = None
        self.turn = asyncio.Lock()

    async def here(self) -> Tab:
        """The tab it works in: the one that is open, unless there was another one before."""
        if self.tab is None or self.tab not in await self.browser.list():
            self.tab = await self.browser.current() or await self.browser.new()
        return self.tab

    async def use(self, name: str, given: dict[str, Any], report: Report) -> str | list[dict[str, Any]]:
        async with self.turn:
            self.browser.used = time.monotonic()
            try:
                return await self._use(name, given, report)
            except BrowserError as e:
                if not self.browser.devtools.connected:
                    raise
                raise ToolError(str(e)) from e
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                raise ToolError(f"Something is missing or wrong in what you gave: {e}") from e
            finally:
                self.browser.used = time.monotonic()

    async def _use(self, name: str, given: dict[str, Any], report: Report) -> str | list[dict[str, Any]]:
        browser = self.browser
        if name == "list_files":
            report(doing="List the files")
            return self._files()
        if name == "read_file":
            return await self._read_file(str(given["name"]), report)
        await browser.open()
        if name == "list_tabs":
            report(doing="List the tabs")
            return await self._tabs()
        if name == "use_tab":
            return await self._use_tab(given, report)
        if name == "open_page":
            return await self._open(given, report)
        tab = await self.here()
        if tab.dialog and name != "answer":
            raise Asks(question(tab.dialog))
        match name:
            case "read_page":
                report(doing=f"Read {tab.title or 'the page'}")
                return self._page(await browser.read(tab), str(given.get("find") or ""), int(given.get("from_line") or 1))
            case "look" if self.sees:
                report(doing="Look at the page")
                picture = await browser.picture(tab)
                report(step={"kind": "look", "text": f"Look at {tab.title or tab.url}", "ok": True} | ({"image": self.keep(picture)} if self.keep else {}))
                return [image(picture)]
            case "wait":
                return await self._wait(tab, given, report)
            case "answer":
                yes = bool(given["yes"])
                return await self._did(tab, f"Answer {'yes' if yes else 'no'}", report, lambda: browser.answer(tab, yes, str(given.get("text") or "")))
            case "click":
                ref = given["ref"]
                return await self._did(tab, f"Click {self._called(tab, ref)}", report, lambda: browser.click(tab, ref, 2 if given.get("twice") else 1))
            case "click_at" if self.sees:
                x, y = float(given["x"]) * tab.scale, float(given["y"]) * tab.scale

                async def at():
                    await browser._mine(tab)
                    await browser.click_at(tab, x, y)
                return await self._did(tab, "Click a place in the picture", report, at)
            case "write":
                ref, text = given["ref"], str(given["text"])

                async def write():
                    await browser.write(tab, ref, text, not given.get("add"))
                    if given.get("enter"):
                        await browser.press(tab, "Enter")
                    await browser.settle(tab)
                return await self._did(tab, f"Write \"{_short(text)}\" into {self._called(tab, ref)}", report, write)
            case "choose":
                options = [str(o) for o in given["options"]]
                return await self._did(tab, f"Choose {_short(', '.join(options))}", report, lambda: browser.choose(tab, given["ref"], options))
            case "press":
                async def press():
                    await browser.press(tab, str(given["key"]))
                    await browser.settle(tab)
                return await self._did(tab, f"Press {given['key']}", report, press)
            case "point":
                return await self._did(tab, f"Point to {self._called(tab, given['ref'])}", report, lambda: browser.hover(tab, given["ref"]))
            case "scroll":
                return await self._did(tab, f"Scroll {given['to']}", report, lambda: browser.scroll(tab, given["to"] == "down", min(20, max(0.1, float(given.get("screens") or 1)))))
            case "go":
                if given["to"] not in ("back", "forward", "reload"):
                    raise ToolError("to is back, forward or reload")
                return await self._did(tab, {"back": "Go back", "forward": "Go forward", "reload": "Load the page again"}[given["to"]], report, lambda: browser.move(tab, given["to"]))
            case "download":
                return await self._did(tab, "Download " + (self._called(tab, given["ref"]) if given.get("ref") else "the page"), report, lambda: browser.download(tab, given.get("ref")))
            case "give_files":
                names = [str(n) for n in given["names"]]
                return await self._did(tab, f"Give the page {', '.join(names)}", report, lambda: browser.give(tab, given["ref"], names))
        raise ToolError(f"There is no tool {name}")

    # ------------------------------------------------------------------ the longer ones

    async def _open(self, given: dict[str, Any], report: Report) -> str:
        url = address(str(given["url"]))
        if given.get("new_tab"):
            self.tab = await self.browser.new()
        tab = await self.here()
        tab.lines = []
        return await self._did(tab, f"Open {url}", report, lambda: self.browser.go(tab, url))

    async def _did(self, tab: Tab, title: str, report: Report, work: Callable[[], Any]) -> str:
        """Does something, and says what is different after it."""
        report(doing=title)
        browser = self.browser
        tabs, files, url, before = {t.number for t in await browser.list()}, {f["name"] for f in browser.list_files()}, tab.url, tab.lines
        try:
            try:
                await work()
            except Asks as e:
                report(step={"kind": "do", "text": title, "ok": True})
                return f"Done. {e}"
        except (ToolError, BrowserError) as e:
            report(step={"kind": "do", "text": title, "output": str(e), "ok": False})
            raise
        report(step={"kind": "do", "text": title, "ok": True})
        said = ["Done."]
        for file in browser.list_files():
            if file["name"] not in files:
                said.append(f"{'Downloaded' if file['done'] else 'Downloading'}: {file['name']}.")
        new = [t for t in await browser.list() if t.number not in tabs]
        if new:  # it is the one that people see now
            self.tab = tab = new[-1]
            await browser.settle(tab)
            said.append(f"This opened a new tab, {tab.number}, in which you are now.")
        if tab.dialog:
            return " ".join([*said, question(tab.dialog)])
        try:
            page = await browser.read(tab)
        except (ToolError, BrowserError) as e:
            return " ".join([*said, str(e)])
        if new or page["url"] != url or not before:
            return " ".join(said) + "\n" + self._page(page)
        old = set(before)
        fresh = [line for line in page["lines"] if line not in old]
        if not fresh:
            return " ".join([*said, "Nothing in the text of the page is different." if page["lines"] == before else "Some of the page is gone, and nothing is new."])
        return " ".join([*said, "New or different in the page:"]) + "\n" + _cut(fresh, self.most // 2)

    def _page(self, page: dict[str, Any], find: str = "", start: int = 1) -> str:
        lines, head = page["lines"], f"{page['title'] or 'No title'}\n{page['url']}"
        if not lines:
            more = {"application/pdf": "This is a PDF. Use download, and then read_file"}.get(page["type"], "There is no text in this page" + (". Use look to see it" if self.sees else ""))
            return f"{head}\n({more})"
        if find:
            words = [w for w in find.lower().split() if len(w) > 1] or [find.lower()]
            hits = [i for i, line in enumerate(lines) if any(w in line.lower() for w in words)]
            near = sorted({n for i in hits for n in range(max(0, i - 2), min(len(lines), i + 3))})
            if not near:
                return f"{head}\n(None of its {len(lines)} lines has {find!r}. read_page without find has all of them)"
            return f"{head}\n" + _cut([f"{'…' if n - 1 not in near and n else ''}{lines[n]}" for n in near], self.most)
        start = min(max(1, start), len(lines))
        size, end = 0, start - 1
        while end < len(lines) and (size := size + len(lines[end]) + 1) <= self.most or end == start - 1:
            end += 1
        rest = f"\n(Line {start} to {end} of {len(lines)}. To go on: read_page with from_line {end + 1}, or find)" if end < len(lines) else ""
        return f"<page>\n{head}\n" + "\n".join(line[: self.most] for line in lines[start - 1:end]) + f"\n</page>{rest}"

    def _called(self, tab: Tab, ref: Any) -> str:
        """What is behind a number, for people."""
        mark = f"[{str(ref).strip('[] ')}]"
        line = next((line.partition(mark)[2] for line in tab.lines if mark in line), "")
        parts = line.split('"')
        return f'"{_short(parts[1])}"' if len(parts) > 2 and parts[1] else parts[0].strip() or "something"

    async def _wait(self, tab: Tab, given: dict[str, Any], report: Report) -> str:
        seconds, text = min(MOST_WAIT, max(0.0, float(given["seconds"]))), str(given.get("text") or "")

        async def wait():
            end, loading = time.monotonic() + seconds, self.browser.downloading
            while time.monotonic() < end:
                if text and await self.browser.ask(tab, "has", text) or loading and not text and not self.browser.downloading:
                    return
                await asyncio.sleep(min(1, max(0.1, end - time.monotonic())))
            if text:
                raise ToolError(f"{text!r} didn't come in {seconds:g} seconds")
        return await self._did(tab, f"Wait for \"{_short(text)}\"" if text else "Wait", report, wait)

    async def _tabs(self) -> str:
        now = await self.here()
        return "\n".join(f"{t.number}: {t.title or 'No title'} ({t.url[:200]}){' <- you are here' if t is now else ''}" for t in await self.browser.list())

    async def _use_tab(self, given: dict[str, Any], report: Report) -> str:
        tab = await self.browser.get(int(given["tab"]))
        if given.get("close"):
            report(step={"kind": "do", "text": f"Close the tab {tab.title}", "ok": True})
            await self.browser.close_tab(tab)
            if tab is self.tab:
                self.tab = None
            return "Closed.\n" + await self._tabs()
        report(step={"kind": "do", "text": f"Go to the tab {tab.title}", "ok": True})
        await self.browser.show(tab)
        self.tab = tab
        return self._page(await self.browser.read(tab))

    def _files(self) -> str:
        files = self.browser.list_files()
        return "\n".join(f"{f['name']} ({_size(f['size'])}{'' if f['done'] else ', not finished yet'})" for f in files[:50]) or "There are no files"

    async def _read_file(self, name: str, report: Report) -> str | list[dict[str, Any]]:
        path = self.browser.file(name)
        report(step={"kind": "do", "text": f"Read {name}", "ok": True})
        if path.stat().st_size > 100 * 2**20:
            raise ToolError("This file is too large to read")
        try:
            read = await asyncio.to_thread(lambda: read_file(name, path.read_bytes()))
        except AttachmentError as e:
            raise ToolError(str(e)) from e
        texts, pictures = "\n".join(p for p in read.parts if isinstance(p, str)), [p for p in read.parts if isinstance(p, bytes)]
        most = self.most * 3
        said = texts[:most] + (f"\n(The rest is left out: these are {most} of {len(texts)} characters)" if len(texts) > most else "")
        if pictures and self.sees:
            return [*([{"type": "text", "text": said}] if said else []), *(image(p) for p in pictures[:4])]
        return said or "There is no text in it that could be read"


def _cut(lines: list[str], most: int) -> str:
    said = "\n".join(lines)
    return said if len(said) <= most else said[:most].rpartition("\n")[0] + "\n(There is more: read_page has all of it)"


def _short(text: str, most: int = 60) -> str:
    one = " ".join(text.split())
    return one if len(one) <= most else one[:most] + "…"


def _size(size: float) -> str:
    for unit in ("bytes", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
