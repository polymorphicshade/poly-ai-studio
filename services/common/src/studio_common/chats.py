"""What was asked for and what was done, with the settings of the model that does it: a folder with chat.json and the pictures."""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .agent import Settings, text
from .attachments import Attached

log = logging.getLogger("uvicorn.error")
EARLIER = 12  # requests to repeat


class NotFound(LookupError):
    pass


class Chat:
    """It is in memory as it is in the file. Only the event loop's thread changes it."""

    def __init__(self, folder: Path, settings: Settings | None = None):
        """``settings``: for a new one."""
        self.folder, self.settings = folder, settings or Settings()
        self.entries: list[dict[str, Any]] = []
        try:
            stored = json.loads((folder / "chat.json").read_text("utf-8"))
            self.entries = [e for e in stored["entries"] if e["role"] in ("user", "assistant") and isinstance(e["text"], str)]
            self.settings = Settings(**stored["settings"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, ValidationError) as e:
            log.warning("%s can't be read completely: %s", folder / "chat.json", e)

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / "chat.part"
        part.write_text(json.dumps({"settings": self.settings.model_dump(), "entries": self.entries}), "utf-8")
        os.replace(part, self.folder / "chat.json")

    def add(self, role: str, said: str, **more: Any) -> dict[str, Any]:
        entry = {"id": uuid.uuid4().hex[:8], "role": role, "text": said, "time": time.time(), **more}
        self.entries.append(entry)
        return entry

    def asked(self, prompt: str, files: Sequence[Attached]) -> dict[str, Any]:
        """A request. Of its files, only the pictures are kept, to show them."""
        pictures = [self.add_image(p) for f in files if f.is_picture for p in f.parts if isinstance(p, bytes)]
        return self.add("user", prompt, images=pictures, files=[f.name for f in files if not f.is_picture])

    def earlier(self, without: dict[str, Any]) -> list[dict[str, Any]]:
        """What was said before, for the model. Without what it must not be told again, which is ``forgotten``."""
        lines = []
        for entry in [e for e in self.entries if e is not without and not e.get("forgotten")][-2 * EARLIER:]:
            said = " ".join((entry["text"] or entry.get("error") or "").split())[:1500]
            had = [*entry.get("files", []), *(["pictures"] if entry.get("images") and entry["role"] == "user" else [])]
            lines.append(f"{'User' if entry['role'] == 'user' else 'You'}: {said}" + (f" (with {', '.join(had)}, which you can't see any more)" if had else ""))
        return [text("<earlier>\n" + "\n".join(lines) + "\n</earlier>")] if lines else []

    def clear(self) -> None:
        self.entries = []
        self.save()
        shutil.rmtree(self.folder / "images", ignore_errors=True)

    def delete(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    # ------------------------------------------------------------------ pictures: JPEG

    def add_image(self, jpeg: bytes) -> str:
        folder = self.folder / "images"
        folder.mkdir(parents=True, exist_ok=True)
        name = uuid.uuid4().hex[:16]
        (folder / f"{name}.jpg").write_bytes(jpeg)
        return name

    def image(self, name: str) -> Path:
        file = self.folder / "images" / f"{name}.jpg"
        if not name.isalnum() or not file.is_file():
            raise NotFound("No such picture")
        return file
