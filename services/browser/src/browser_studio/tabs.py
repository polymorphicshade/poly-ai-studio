"""The browser's tabs: what is in them, and doing in them what a person does with mouse and keyboard.

A tab is only listened to while something is done in it. Pages of the browser itself, of add-ons (such as a password manager) and of AI Studio can't be read
or used from here."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import ipaddress
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from PIL import Image

from studio_common.agent import ToolError

from .devtools import BrowserError, Control, Devtools

SCRIPT = Path(__file__).with_name("page.js").read_text("utf-8")
TO_START = 100       # seconds
TO_SETTLE = 12       # until a page counts as loaded, whatever it still does
MOST_FRAMES = 16     # that are read in a page
PICTURE = 1024       # pixels on the longer side
STORE = "https://chromewebstore.google.com/category/extensions"
KEYS = {  # name: key, code, number, text
    "Enter": ("Enter", "Enter", 13, "\r"), "Tab": ("Tab", "Tab", 9, ""), "Escape": ("Escape", "Escape", 27, ""), "Backspace": ("Backspace", "Backspace", 8, ""), "Delete": ("Delete", "Delete", 46, ""),
    "Space": (" ", "Space", 32, " "), "ArrowUp": ("ArrowUp", "ArrowUp", 38, ""), "ArrowDown": ("ArrowDown", "ArrowDown", 40, ""), "ArrowLeft": ("ArrowLeft", "ArrowLeft", 37, ""),
    "ArrowRight": ("ArrowRight", "ArrowRight", 39, ""), "PageUp": ("PageUp", "PageUp", 33, ""), "PageDown": ("PageDown", "PageDown", 34, ""), "Home": ("Home", "Home", 36, ""), "End": ("End", "End", 35, ""),
}
MODIFIERS = {"Alt": 1, "Control": 2, "Shift": 8}
GONE = "is not there any more. Read the page again: the numbers are new then"


def is_web(url: str) -> bool:
    return url.startswith(("http://", "https://")) or url in ("", "about:blank")


def address(given: str) -> str:
    """As a person types it: https:// can be left out."""
    url = given.strip()
    if "://" not in url and not url.startswith(("about:", "data:", "javascript:", "file:", "chrome:", "view-source:", "blob:")):
        url = f"https://{url}"
    try:
        parts = urlsplit(url)
        if parts.scheme in ("http", "https") and parts.hostname and not any(c.isspace() for c in url):
            return url
    except ValueError:
        pass
    raise ToolError(f"{given[:200]} isn't the address of a web page. It has to be like https://example.com/page")


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal"))


class Asks(ToolError):
    """The page shows a small window with a question, and does nothing else until it is answered."""


@dataclass
class Frame:
    session: str
    id: str
    parent: str = ""     # the session that it is shown in, if it has one of its own
    world: int | None = None


@dataclass
class Tab:
    number: int
    target: str
    title: str = ""
    url: str = ""
    session: str = ""
    frames: dict[int, Frame] = field(default_factory=dict)   # by number, as in f2e5. 0 is the page itself
    dialog: dict[str, Any] | None = None                     # a question of the page that waits for an answer
    asked: asyncio.Event = field(default_factory=asyncio.Event)
    lines: list[str] = field(default_factory=list)           # what was last read
    scale: float = 1                                         # from the last picture to the page


class Browser:
    """It is opened when it is needed. ``used`` says when that was last."""

    def __init__(self, control: Control, devtools: Devtools, files: Path, there: str):
        """``there``: what the folder with the files is called in the browser's container."""
        self.control, self.devtools, self.files, self.there = control, devtools, files, there
        self.tabs: dict[str, Tab] = {}
        self.count = 0
        self.used = time.monotonic()
        self.opening = asyncio.Lock()
        self.tasks: set[asyncio.Future] = set()

    async def state(self) -> dict[str, Any]:
        return await self.control.ask("state")

    async def open(self) -> None:
        self.used = time.monotonic()
        async with self.opening:
            if self.devtools.connected:
                return
            await self.control.ask("start", TO_START)
            self.tabs.clear()  # their sessions ended with the connection
            await self.devtools.connect()

    async def close(self) -> None:
        """Its tabs are there again next time."""
        async with self.opening:
            await self.devtools.close()
            self.tabs.clear()
            await self.control.ask("stop", 30)

    async def release(self) -> None:
        """Lets go of the tabs. The browser stays open."""
        await self.devtools.close()
        self.tabs.clear()

    # ------------------------------------------------------------------ tabs

    async def list(self) -> list[Tab]:
        """Those with web pages."""
        await self.open()
        targets = [t for t in (await self.devtools.send("Target.getTargets"))["targetInfos"] if t["type"] == "page" and not t.get("subtype")]
        for gone in self.tabs.keys() - {t["targetId"] for t in targets}:
            del self.tabs[gone]
        out = []
        for target in targets:
            if not is_web(target["url"]):
                continue
            if (tab := self.tabs.get(target["targetId"])) is None:
                self.count += 1
                tab = self.tabs[target["targetId"]] = Tab(self.count, target["targetId"])
            tab.title, tab.url = target["title"], target["url"]
            out.append(tab)
        return sorted(out, key=lambda t: t.number)

    async def get(self, number: int) -> Tab:
        for tab in await self.list():
            if tab.number == number:
                return tab
        raise ToolError(f"There is no tab {number} with a web page. list_tabs says which there are")

    async def current(self) -> Tab | None:
        """The one that people see, if it is a web page."""
        async def shown(tab: Tab) -> bool:
            listened = bool(tab.session)
            try:
                async with asyncio.timeout(4):
                    return (await self.ask(tab, "look"))["shown"]
            except Asks:
                return True
            except (BrowserError, TimeoutError):  # such as one that hasn't been loaded since the browser was opened
                return False
            finally:
                if not listened:
                    await self._leave(tab)

        tabs = await self.list()
        return next((tab for tab, is_shown in zip(tabs, await asyncio.gather(*(shown(t) for t in tabs)), strict=True) if is_shown), None)

    async def _leave(self, tab: Tab) -> None:
        session, tab.session = tab.session, ""
        if session:
            self.devtools.listeners.pop(session, None)
            with contextlib.suppress(BrowserError):
                await self.devtools.send("Target.detachFromTarget", sessionId=session)

    async def people(self, url: str) -> None:
        """A new tab, also for pages of the browser itself."""
        await self.open()
        await self.devtools.send("Target.createTarget", url=url)

    async def new(self, url: str = "about:blank") -> Tab:
        await self.open()
        target = (await self.devtools.send("Target.createTarget", url="about:blank"))["targetId"]
        tab = next((t for t in await self.list() if t.target == target), None)
        if tab is None:
            raise BrowserError("The new tab was closed")
        if url != "about:blank":
            await self.go(tab, url)
        return tab

    async def show(self, tab: Tab) -> None:
        await self.devtools.send("Target.activateTarget", targetId=tab.target)

    async def close_tab(self, tab: Tab) -> None:
        if len([t for t in (await self.devtools.send("Target.getTargets"))["targetInfos"] if t["type"] == "page"]) == 1:
            await self.devtools.send("Target.createTarget", url="about:blank")  # without any, the browser would end
        await self.devtools.send("Target.closeTarget", targetId=tab.target)
        self.tabs.pop(tab.target, None)

    async def attach(self, tab: Tab) -> None:
        """Begins to listen to a tab, and to the frames in it that have a process of their own."""
        if tab.session:
            return
        session = (await self.devtools.send("Target.attachToTarget", targetId=tab.target, flatten=True))["sessionId"]
        tab.frames, tab.dialog = {0: Frame(session, tab.target)}, None
        tab.asked.clear()
        self.devtools.listeners[session] = lambda method, params: self._event(tab, session, method, params)
        await self.devtools.send("Page.enable", session)
        await self.devtools.send("Emulation.setFocusEmulationEnabled", session, enabled=True)  # people look at the chat next to it
        await self.devtools.send("Target.setAutoAttach", session, autoAttach=True, waitForDebuggerOnStart=False, flatten=True)
        tab.session = session

    def _event(self, tab: Tab, session: str, method: str, params: dict[str, Any]) -> None:
        if method == "Page.javascriptDialogOpening":
            tab.dialog = params
            tab.asked.set()
        elif method == "Page.javascriptDialogClosed":
            tab.dialog = None
            tab.asked.clear()
        elif method == "Target.attachedToTarget" and params["targetInfo"]["type"] == "iframe":
            child, info = params["sessionId"], params["targetInfo"]
            tab.frames[max(tab.frames, default=0) + 1] = Frame(child, info["targetId"], session)
            self.devtools.listeners[child] = lambda m, p: self._event(tab, child, m, p)
            task = asyncio.ensure_future(self._deeper(child))
            self.tasks.add(task)  # or it could be forgotten halfway
            task.add_done_callback(self.tasks.discard)
        elif method == "Target.detachedFromTarget":
            self.devtools.listeners.pop(params["sessionId"], None)
            for number in [n for n, f in tab.frames.items() if f.session == params["sessionId"]]:
                del tab.frames[number]
            if params["sessionId"] == tab.session:
                tab.session = ""

    async def _deeper(self, session: str) -> None:
        with contextlib.suppress(BrowserError):
            await self.devtools.send("Page.enable", session)
            await self.devtools.send("Target.setAutoAttach", session, autoAttach=True, waitForDebuggerOnStart=False, flatten=True)

    # ------------------------------------------------------------------ talking with a page

    async def send(self, tab: Tab, method: str, frame: Frame | None = None, timeout: float = 30, **params: Any) -> dict[str, Any]:
        """Like the DevTools' own, but doesn't wait for an answer while the page asks something."""
        await self.attach(tab)
        if tab.dialog:
            raise Asks(question(tab.dialog))
        answer, asked = asyncio.ensure_future(self.devtools.send(method, frame.session if frame else tab.session, timeout, **params)), asyncio.ensure_future(tab.asked.wait())
        try:
            await asyncio.wait({answer, asked}, return_when=asyncio.FIRST_COMPLETED)
            if answer.done():
                return answer.result()
            raise Asks(question(tab.dialog or {}))
        except BrowserError as e:
            if "Session with given id" in str(e):  # listen to it again next time
                tab.session = ""
            raise
        finally:
            asked.cancel()
            if not answer.done():
                answer.cancel()

    async def _world(self, tab: Tab, frame: Frame) -> int:
        if (world := frame.world) is None:
            world = (await self.send(tab, "Page.createIsolatedWorld", frame, frameId=frame.id, worldName="ai-studio"))["executionContextId"]
            await self.send(tab, "Runtime.evaluate", frame, expression=SCRIPT, contextId=world)
            frame.world = world
        return world

    async def ask(self, tab: Tab, function: str, *given: Any, frame: Frame | None = None, element: bool = False, timeout: float = 20) -> Any:
        """Calls a function of page.js. ``element``: it returns one, and this its id."""
        await self.attach(tab)
        frame = frame or tab.frames[0]
        for last in (False, True):
            try:
                world = await self._world(tab, frame)
                answer = await self.send(tab, "Runtime.evaluate", frame, timeout, expression=f"aiStudio.{function}({', '.join(json.dumps(g) for g in given)})", contextId=world, returnByValue=not element)
                break
            except BrowserError as e:
                frame.world = None  # another page has come in the meantime
                if last or "answer" in str(e) or "closed" in str(e):
                    raise
                if frame is tab.frames.get(0):
                    frame.id = (await self.send(tab, "Page.getFrameTree"))["frameTree"]["frame"]["id"]
        if "exceptionDetails" in answer:
            raise BrowserError("This page can't be read")
        return answer["result"].get("objectId") if element else answer["result"].get("value")

    async def _frames(self, tab: Tab) -> dict[int, Frame]:
        """All frames with web pages, also those without a process of their own."""
        await self.attach(tab)
        known, there = {f.id for f in tab.frames.values()}, set()
        for frame in list({f.session: f for f in tab.frames.values()}.values()):
            with contextlib.suppress(BrowserError):
                waiting = [(await self.send(tab, "Page.getFrameTree", frame))["frameTree"]]
                while waiting:
                    node = waiting.pop(0)
                    waiting += node.get("childFrames", [])
                    if not node["frame"].get("url", "").startswith(("http://", "https://", "about:", "blob:", "data:")):  # an add-on's
                        continue
                    there.add(node["frame"]["id"])
                    if node["frame"]["id"] not in known:
                        tab.frames[max(tab.frames) + 1] = Frame(frame.session, node["frame"]["id"], frame.parent)
        for number in [n for n, f in tab.frames.items() if n and not f.parent and f.id not in there]:
            del tab.frames[number]
        return dict([(n, f) for n, f in sorted(tab.frames.items()) if n == 0 or f.id in there][:MOST_FRAMES])

    async def _mine(self, tab: Tab) -> None:
        """Whether it still shows a web page, which a person could look at now. Pages of AI Studio itself are for people: what is kept from models is shown there."""
        if tab not in await self.list():
            raise ToolError("This tab was closed, or shows a page of the browser itself, which you can't read or use. Open another one")
        now = await self.ask(tab, "look")
        if now["studio"]:
            raise ToolError("This is a page of AI Studio itself. You can't read or use it. Open another one")
        if not now["shown"]:
            await self.show(tab)

    async def settle(self, tab: Tab, most: float = TO_SETTLE) -> None:
        """Waits until a page has loaded, and doesn't load anything more for a moment."""
        end, before, calm = time.monotonic() + most, None, 0
        await asyncio.sleep(0.3)
        while time.monotonic() < end and not tab.dialog:
            try:
                now = await self.ask(tab, "state", timeout=5)
            except BrowserError:
                if not self.devtools.connected:
                    raise
                now = None
            except Asks:
                return
            calm = calm + 1 if now and now == before and now.startswith("complete") else 0
            if calm >= 2:
                return
            before = now
            await asyncio.sleep(0.25)

    # ------------------------------------------------------------------ what can be done

    async def go(self, tab: Tab, url: str) -> None:
        answer = await self.send(tab, "Page.navigate", timeout=60, url=url)
        if why := answer.get("errorText"):
            if why == "net::ERR_ABORTED":  # it is a file
                await asyncio.sleep(0.5)
                return
            raise ToolError(f"{url} can't be opened ({why.removeprefix('net::')})." + (" Addresses of the local network are closed to this browser. The user can open them with BROWSER_LOCAL_ADDRESSES in AI Studio's .env file" if is_local(url) else ""))
        await self.settle(tab)

    async def move(self, tab: Tab, where: str) -> None:
        """back, forward or reload."""
        if where == "reload":
            await self.send(tab, "Page.reload")
        else:
            history = await self.send(tab, "Page.getNavigationHistory")
            place = history["currentIndex"] + (1 if where == "forward" else -1)
            if not 0 <= place < len(history["entries"]):
                raise ToolError(f"There is no page to go {where} to")
            await self.send(tab, "Page.navigateToHistoryEntry", entryId=history["entries"][place]["id"])
        await self.settle(tab)

    async def read(self, tab: Tab) -> dict[str, Any]:
        """title, url, type, and lines with everything in the page."""
        await self._mine(tab)
        found = await self.ask(tab, "read")
        lines = list(found["lines"])
        for number, frame in (await self._frames(tab)).items():
            if number:
                with contextlib.suppress(BrowserError):
                    inside = await self.ask(tab, "read", frame=frame, timeout=5)
                    if inside.get("lines"):
                        lines += ["--- in a frame of the page:", *(_named(line, number) for line in inside["lines"]), "--- end of the frame"]
        tab.lines = lines
        return {**{k: found[k] for k in ("title", "type", "y", "height", "all")}, "url": tab.url, "lines": lines}

    def _place(self, tab: Tab, ref: str | int) -> tuple[Frame, int]:
        frame, _, number = str(ref).strip("[] ").removeprefix("f").rpartition("e")
        try:
            return tab.frames[int(frame or 0)], int(number)
        except (KeyError, ValueError):
            raise ToolError(f"[{ref}] {GONE}") from None

    async def kind(self, tab: Tab, ref: str | int) -> tuple[Frame, int, str]:
        frame, number = self._place(tab, ref)
        if (kind := await self.ask(tab, "kind", number, frame=frame)) == "gone":
            raise ToolError(f"[{ref}] {GONE}")
        return frame, number, kind

    async def _middle(self, tab: Tab, frame: Frame, number: int, ref: str | int) -> tuple[float, float]:
        """Where an element is in the tab, after scrolling to it."""
        element = await self.ask(tab, "get", number, frame=frame, element=True)
        try:
            await self.send(tab, "DOM.scrollIntoViewIfNeeded", frame, objectId=element)
            await asyncio.sleep(0.15)
            quads = (await self.send(tab, "DOM.getContentQuads", frame, objectId=element))["quads"]
        except BrowserError as e:
            raise ToolError(f"[{ref}] can't be seen, so it can't be clicked. Something may have to be opened first") from e
        for q in quads:
            if abs((q[2] - q[0]) * (q[7] - q[1]) - (q[3] - q[1]) * (q[6] - q[0])) > 1:
                x, y = sum(q[::2]) / 4, sum(q[1::2]) / 4
                break
        else:
            raise ToolError(f"[{ref}] has no size, so it can't be clicked. Something may have to be opened first")
        if frame.id == self._top(tab, frame) and (other := await self.ask(tab, "covered", number, x, y, frame=frame)):
            raise ToolError(f"[{ref}] is behind something else: {other}. Close or answer that first")
        while frame.parent:  # a frame with a process of its own counts from its own corner
            owner = (await self.devtools.send("DOM.getFrameOwner", frame.parent, frameId=self._top(tab, frame)))["backendNodeId"]
            box = (await self.devtools.send("DOM.getBoxModel", frame.parent, backendNodeId=owner))["model"]["content"]
            x, y = x + box[0], y + box[1]
            frame = next(f for f in tab.frames.values() if f.session == frame.parent)
        return x, y

    @staticmethod
    def _top(tab: Tab, frame: Frame) -> str:
        """The first frame in its process."""
        return next(f.id for f in tab.frames.values() if f.session == frame.session)

    async def click(self, tab: Tab, ref: str | int, times: int = 1) -> None:
        await self._mine(tab)
        frame, number, kind = await self.kind(tab, ref)
        if kind == "file":
            raise ToolError(f"[{ref}] takes files. Use give_files")
        await self.click_at(tab, *await self._middle(tab, frame, number, ref), times)

    async def click_at(self, tab: Tab, x: float, y: float, times: int = 1, settle: float = TO_SETTLE) -> None:
        mouse = {"x": x, "y": y}
        await self.send(tab, "Input.dispatchMouseEvent", type="mouseMoved", **mouse)
        for n in range(1, times + 1):
            await self.send(tab, "Input.dispatchMouseEvent", type="mousePressed", button="left", buttons=1, clickCount=n, **mouse)
            await self.send(tab, "Input.dispatchMouseEvent", type="mouseReleased", button="left", clickCount=n, **mouse)
        await self.settle(tab, settle)

    async def hover(self, tab: Tab, ref: str | int) -> None:
        await self._mine(tab)
        frame, number, _ = await self.kind(tab, ref)
        x, y = await self._middle(tab, frame, number, ref)
        await self.send(tab, "Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
        await self.settle(tab, 3)

    async def write(self, tab: Tab, ref: str | int, text: str, replace: bool = True) -> None:
        await self._mine(tab)
        frame, number, _ = await self.kind(tab, ref)
        why = await self.ask(tab, "prepare", number, replace, frame=frame)
        if why == "secret":
            raise ToolError("This field is for a password or the number of a card. Only the user fills in those, by hand or with a password manager. End here, and ask for it")
        if why == "other":
            raise ToolError(f"[{ref}] takes no text. Click it, or use choose for a list")
        if why == "locked":
            raise ToolError(f"[{ref}] can't be changed now")
        if why == "set":
            if not await self.ask(tab, "set", number, text, frame=frame):
                raise ToolError("This field doesn't take that. A date is like 2031-05-24, a time like 14:30, a colour like #ff8800")
            return
        await self.click_at(tab, *await self._middle(tab, frame, number, ref), settle=1)
        await self.ask(tab, "prepare", number, replace, frame=frame)
        if text:
            await self.send(tab, "Input.insertText", text=text)
        elif replace:
            await self.press(tab, "Delete")

    async def press(self, tab: Tab, keys: str) -> None:
        *held, name = [k.strip() for k in keys.split("+")]
        if any(h not in MODIFIERS for h in held) or name not in KEYS and not (held == ["Control"] and name.lower() == "a"):
            raise ToolError(f"{keys} can't be pressed here. There are {', '.join(KEYS)}, also with Control+, Shift+ or Alt+, and Control+A. Use write for text")
        await self._mine(tab)
        key, code, number, text = KEYS.get(name, ("a", "KeyA", 65, ""))
        # A frame with a process of its own gets its keys from the tab, as the one that is in use
        given: dict[str, Any] = {"key": key, "code": code, "windowsVirtualKeyCode": number, "modifiers": sum(MODIFIERS[h] for h in held)}
        if name.lower() == "a":
            given["commands"] = ["selectAll"]
        await self.send(tab, "Input.dispatchKeyEvent", type="keyDown" if text or "commands" in given else "rawKeyDown", **given, **({"text": text} if text and not {"Control", "Alt"} & set(held) else {}))
        await self.send(tab, "Input.dispatchKeyEvent", type="keyUp", **{k: v for k, v in given.items() if k != "commands"})

    async def choose(self, tab: Tab, ref: str | int, options: list[str]) -> None:
        await self._mine(tab)
        frame, number, _ = await self.kind(tab, ref)
        answer = await self.ask(tab, "choose", number, options, frame=frame)
        if answer.get("no"):
            raise ToolError(f"[{ref}] isn't such a list. Click it, and read what opens")
        if answer.get("missing"):
            raise ToolError(f"The list has no {', '.join(answer['missing'])}")
        await self.settle(tab)

    async def scroll(self, tab: Tab, down: bool, pages: float = 1) -> None:
        await self._mine(tab)
        size = await self.ask(tab, "look")
        await self.send(tab, "Input.dispatchMouseEvent", type="mouseWheel", x=size["width"] / 2, y=size["height"] / 2, deltaX=0, deltaY=(1 if down else -1) * pages * size["height"] * 0.85)
        await self.settle(tab, 4)

    async def give(self, tab: Tab, ref: str | int, names: list[str]) -> None:
        """Files from the folder of this service."""
        await self._mine(tab)
        frame, number, kind = await self.kind(tab, ref)
        if kind != "file":
            raise ToolError(f"[{ref}] takes no files. Look for a field for files")
        for name in names:
            self.file(name)
        element = await self.ask(tab, "get", number, frame=frame, element=True)
        await self.send(tab, "DOM.setFileInputFiles", frame, files=[f"{self.there}/{name}" for name in names], objectId=element)
        await self.settle(tab)

    async def download(self, tab: Tab, ref: str | int | None) -> None:
        await self._mine(tab)
        frame, number = tab.frames[0], 0
        if ref is not None:
            frame, number, _ = await self.kind(tab, ref)
        if not await self.ask(tab, "download", number, frame=frame):
            raise ToolError("There is nothing to download at that address")
        await asyncio.sleep(1)

    async def answer(self, tab: Tab, yes: bool, text: str = "") -> None:
        if not tab.dialog:
            raise ToolError("The page doesn't ask anything")
        await self.devtools.send("Page.handleJavaScriptDialog", tab.session, accept=yes, promptText=text)
        tab.dialog = None
        tab.asked.clear()
        await self.settle(tab)

    async def picture(self, tab: Tab) -> bytes:
        """What can be seen of the page now, as JPEG."""
        await self._mine(tab)
        frames = list((await self._frames(tab)).values())
        try:
            for frame in frames:
                with contextlib.suppress(BrowserError):
                    await self.ask(tab, "dots", True, frame=frame, timeout=5)
            data = base64.b64decode((await self.send(tab, "Page.captureScreenshot", format="jpeg", quality=80))["data"])
        finally:
            for frame in frames:
                with contextlib.suppress(BrowserError, ToolError):
                    await self.ask(tab, "dots", False, frame=frame, timeout=5)
        width = (await self.ask(tab, "look"))["width"]

        def small() -> tuple[bytes, int]:
            image, out = Image.open(io.BytesIO(data)).convert("RGB"), io.BytesIO()
            image.thumbnail((PICTURE, PICTURE))
            image.save(out, "JPEG", quality=85)
            return out.getvalue(), image.width

        jpeg, shown = await asyncio.to_thread(small)
        tab.scale = width / shown
        return jpeg

    # ------------------------------------------------------------------ files

    def file(self, name: str) -> Path:
        """One of the files that are there."""
        path = self.files / name
        if not name or Path(name).name != name or "\\" in name or name.startswith(".") or path.is_symlink() or not path.is_file():
            raise ToolError(f"There is no file {name[:200]}. list_files says which there are")
        return path

    def list_files(self) -> list[dict[str, Any]]:
        """The newest first. ``done``: it is completely there."""
        out = []
        with contextlib.suppress(FileNotFoundError):
            for path in self.files.iterdir():
                with contextlib.suppress(OSError):
                    if path.is_file() and not path.is_symlink() and not path.name.startswith("."):
                        about = path.stat()
                        out.append({"name": path.name, "size": about.st_size, "time": about.st_mtime, "done": path.suffix != ".crdownload"})
        return sorted(out, key=lambda f: -f["time"])

    @property
    def downloading(self) -> bool:
        return any(not f["done"] and time.time() - f["time"] < 300 for f in self.list_files())


def _named(line: str, frame: int) -> str:
    """The numbers in a frame's line, with the frame's own in front. Text in a page that looks the same does no harm."""
    return re.sub(r"\[(\d+)\]", rf"[f{frame}e\1]", line)


def question(dialog: dict[str, Any]) -> str:
    return f"The page waits for an answer in a small window ({dialog.get('type', 'alert')}): {str(dialog.get('message', ''))[:500]!r}. Use answer first"
