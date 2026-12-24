"""The files the services made: ``<outputs>/<service id>/...``, whether a service is running or not.

A file is named by its path below the outputs folder, e.g. ``qwen-image/3f2a/0.png``. What belongs to a result, such as
the JSON with its settings, isn't listed by itself: it is counted, zipped and deleted with it.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Iterable, Iterator, Mapping, Optional
from urllib.parse import unquote

from PIL import Image

from .services import Service

log = logging.getLogger("uvicorn.error")

# Only these are shown in the browser; anything else is downloaded, as it could be a web page with a script.
TYPES = {
    "image": {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".avif": "image/avif"},
    "video": {".mp4": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime", ".mkv": "video/x-matroska"},
    "audio": {".wav": "audio/wav", ".mp3": "audio/mpeg", ".flac": "audio/flac", ".ogg": "audio/ogg", ".opus": "audio/ogg", ".m4a": "audio/mp4"},
}
SORTS = {"newest": (lambda e: e.modified, True), "oldest": (lambda e: e.modified, False), "largest": (lambda e: e.size, True),
         "name": (lambda e: e.path.rpartition("/")[2].lower(), False)}
JOB_FILE = "job.json"  # describes everything in a folder that is one job's own


def kind_of(name: str) -> str:
    suffix = os.path.splitext(name)[1].lower()
    return next((kind for kind, types in TYPES.items() if suffix in types), "other")


def media_type(name: str) -> Optional[str]:
    suffix = os.path.splitext(name)[1].lower()
    return next((types[suffix] for types in TYPES.values() if suffix in types), None)


@dataclass(frozen=True)
class Entry:
    path: str                   # below the outputs folder, with slashes
    service: str
    kind: str
    size: int                   # with what belongs to it
    modified: float
    file: Path
    extras: tuple[Path, ...] = ()  # what belongs to it
    count: int = 1              # the files in a folder

    def matches(self, service: Optional[str], kind: Optional[str], search: str, before: Optional[float] = None) -> bool:
        return (service in (None, self.service) and kind in (None, self.kind) and all(word in self.path.lower() for word in search.lower().split())
                and (before is None or self.modified <= before))

    def files(self) -> list[Path]:
        if self.kind == "folder":
            return sorted(p for p in self.file.rglob("*") if p.is_file())
        return [self.file, *self.extras]


def _owners(names: Iterable[str]) -> dict[str, list[str]]:
    """{an extra file: the results it belongs to} for the names in one folder.

    ``a.json`` and ``a.txt`` belong to ``a.png`` and ``a_33.mp4``; a picture ``a.png`` only to a video ``a_33.mp4``."""
    by_stem: dict[str, list[str]] = {}
    videos: dict[str, list[str]] = {}
    media = [n for n in names if kind_of(n) != "other"]
    for name in media:
        stem = os.path.splitext(name)[0]
        by_stem.setdefault(stem, []).append(name)
        for _ in range(2):  # _33, but also _combined_v1
            stem, underscore, _ = stem.rpartition("_")
            if underscore:
                by_stem.setdefault(stem, []).append(name)
                if kind_of(name) == "video":
                    videos.setdefault(stem, []).append(name)
    owners = {}
    for name in names:
        stem, suffix = os.path.splitext(name)
        if name == JOB_FILE:
            found = media
        elif suffix.lower() in (".json", ".txt"):
            found = by_stem.get(stem)
        elif kind_of(name) == "image":
            found = videos.get(stem)
        else:
            found = None
        if found:
            owners[name] = found
    # A start picture that belongs to a video has nothing of its own.
    return {name: [r for r in found if r not in owners] or found for name, found in owners.items()}


class Files:
    def __init__(self, root: Path, services: Mapping[str, Service]):
        self.root, self.services = root, services

    # ------------------------------------------------------------------ finding

    def _scan(self, service: Service) -> Iterator[Entry]:
        base = self.root / service.id
        for folder, dirs, names in os.walk(base):
            here = Path(folder)
            for name in list(dirs):
                if name.startswith("."):
                    dirs.remove(name)
                elif service.bundles and (here / name).relative_to(base).match(service.bundles):
                    dirs.remove(name)
                    if entry := self._bundle(service, here / name):
                        yield entry
            stats = {}
            for name in names:
                try:
                    if not name.startswith("."):
                        stats[name] = (here / name).stat()
                except OSError:  # it was deleted just now
                    continue
            owners = _owners(stats)
            extras: dict[str, list[str]] = {}
            for extra, results in owners.items():
                extras.setdefault(results[0], []).append(extra)  # counted once
            of: dict[str, list[Path]] = {}
            for extra, results in owners.items():
                for result in results:
                    of.setdefault(result, []).append(here / extra)
            for name, stat in stats.items():
                if name not in owners:
                    yield Entry(self._path(here / name), service.id, kind_of(name), stat.st_size + sum(stats[e].st_size for e in extras.get(name, ())),
                                stat.st_mtime, here / name, tuple(of.get(name, ())))

    def _bundle(self, service: Service, folder: Path) -> Optional[Entry]:
        try:
            stats = [p.stat() for p in folder.rglob("*") if p.is_file()]
            return Entry(self._path(folder), service.id, "folder", sum(s.st_size for s in stats), folder.stat().st_mtime, folder, count=len(stats))
        except OSError:
            return None

    def _path(self, file: Path) -> str:
        return file.relative_to(self.root).as_posix()

    def find(self, service: Optional[str] = None, kind: Optional[str] = None, search: str = "", before: Optional[float] = None) -> list[Entry]:
        """The entries that match; all of them without a filter."""
        return [e for s in self.services.values() if service in (None, s.id) for e in self._scan(s) if e.matches(None, kind, search, before)]

    def pick(self, paths: Iterable[str]) -> tuple[list[Entry], list[str]]:
        """The entries with these paths, and the paths that aren't there. Only what is listed can be picked."""
        wanted = list(dict.fromkeys(paths))
        ids = {p.split("/", 1)[0] for p in wanted}
        there = {e.path: e for s in self.services.values() if s.id in ids for e in self._scan(s)}
        return [there[p] for p in wanted if p in there], [p for p in wanted if p not in there]

    def locate(self, path: str) -> Optional[Path]:
        """The file or folder at a path, if it is one of a service's."""
        parts = path.split("/")
        if parts[0] not in self.services or len(parts) < 2 or any(p.startswith(".") or not p for p in parts):
            return None
        base = (self.root / parts[0]).resolve()
        file = (self.root / path).resolve()
        return file if file != base and file.is_relative_to(base) and file.exists() else None

    # ------------------------------------------------------------------ using

    def thumbnail(self, path: str, size: int = 160) -> Optional[bytes]:
        file = self.locate(path)
        if file and file.is_dir():
            file = next((p for p in sorted(file.iterdir()) if kind_of(p.name) == "image"), None)
        if not file or kind_of(file.name) != "image":
            return None
        try:
            with Image.open(file) as image:
                image.draft("RGB", (size * 2, size * 2))
                image.thumbnail((size, size))
                out = io.BytesIO()
                # Cutouts are transparent.
                image.convert("RGBA" if image.has_transparency_data else "RGB").save(out, "WEBP", quality=80)
                return out.getvalue()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            return None

    def delete(self, entries: Iterable[Entry]) -> tuple[list[str], dict[str, str]]:
        """Returns the deleted paths, and {path: why} of those that couldn't be."""
        deleted, failed, folders = [], {}, {}
        for entry in entries:
            try:
                if entry.kind == "folder":
                    shutil.rmtree(entry.file)
                else:
                    entry.file.unlink(missing_ok=True)
                    folders.setdefault(entry.file.parent, set()).update(entry.extras)
                deleted.append(entry.path)
            except OSError as e:
                failed[entry.path] = e.strerror or str(e)
        for folder, extras in folders.items():  # what belonged only to deleted ones goes too
            try:
                names = {e.name for e in extras}
                owners = _owners([p.name for p in folder.iterdir()])
                gone = [e for e in extras if not set(owners.get(e.name, ())) - names]
                for extra in gone:
                    extra.unlink(missing_ok=True)
                if any(e.name == JOB_FILE for e in gone):
                    folder.rmdir()  # the job's own; other folders may be expected to be there
            except OSError:
                continue
        return deleted, failed


class _Sink:
    """What zipfile writes to; it can't seek, so the zip is made to be streamed."""

    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, data) -> int:
        self.parts.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data, self.parts = b"".join(self.parts), []
        return data


def zip_stream(entries: Iterable[Entry], root: Path) -> Iterator[bytes]:
    """A zip file, made while it is sent: nothing is stored on the way. Pictures and the like don't get any smaller."""
    sink, seen = _Sink(), set()
    with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED) as archive:
        for entry in entries:
            for file in entry.files():
                if file in seen:
                    continue
                seen.add(file)
                try:
                    source = open(file, "rb")
                    info = zipfile.ZipInfo.from_file(file, file.relative_to(root).as_posix(), strict_timestamps=False)
                except OSError:  # it was deleted just now
                    continue
                with source, archive.open(info, "w", force_zip64=True) as target:
                    while chunk := source.read(1024 * 1024):
                        target.write(chunk)
                        yield sink.take()
    yield sink.take()


# ---------------------------------------------------------------------------- keeping answers

class Keeper:
    """Keeps a copy of the results that a service only sends and doesn't store itself."""

    def __init__(self, root: Path):
        self.root = root

    def wants(self, service: Service, method: str, path: str, status: int, headers: Mapping[str, str]) -> bool:
        kind = headers.get("content-type", "").split(";")[0].strip()
        return (method == "POST" and status == 200 and bool(re.fullmatch(service.saves, path)) and "content-encoding" not in headers
                and (kind.startswith("audio/") or kind == "application/zip"))

    async def copy(self, chunks: AsyncIterator[bytes], service: Service, path: str, headers: Mapping[str, str]) -> AsyncIterator[bytes]:
        """Passes the answer on, and stores it once it is complete. A problem with the disk never gets in its way."""
        now = time.time()
        stem = time.strftime("%Y%m%d_%H%M%S", time.localtime(now)) + f"_{int(now * 1000) % 1000:03d}_{path.rstrip('/').rpartition('/')[2]}"
        temporary = self.root / service.id / f".{stem}.part"
        file = None
        try:
            try:
                temporary.parent.mkdir(parents=True, exist_ok=True)
                file = open(temporary, "wb")
            except OSError as e:
                log.warning("%s's result could not be kept: %s", service.name, e)
            async for chunk in chunks:
                if file:
                    try:
                        file.write(chunk)
                    except OSError as e:
                        log.warning("%s's result could not be kept: %s", service.name, e)
                        file.close()
                        file = None
                yield chunk
            if file:
                file.close()
                try:
                    self._store(temporary, stem, headers)
                except (OSError, ValueError, zipfile.BadZipFile) as e:
                    log.warning("%s's result could not be kept: %s", service.name, e)
        finally:
            if file:
                file.close()
            temporary.unlink(missing_ok=True)

    def _store(self, temporary: Path, stem: str, headers: Mapping[str, str]) -> None:
        folder = temporary.parent
        kind = headers["content-type"].split(";")[0].strip()
        if kind != "application/zip":
            suffix = next((s for s, t in TYPES["audio"].items() if t == kind), ".wav")
            self._describe(folder / f"{stem}.json", headers.get("x-tts-metadata"))
            os.replace(temporary, folder / f"{stem}{suffix}")
            return
        with zipfile.ZipFile(temporary) as archive:  # several takes
            names = [n for n in archive.namelist() if kind_of(n) == "audio"]
            about = {}
            if "metadata.json" in archive.namelist():
                about = {m.get("file"): m for m in json.loads(archive.read("metadata.json")) if isinstance(m, dict)}
            for i, name in enumerate(names, 1):
                target = folder / f"{stem}-{i:02d}{os.path.splitext(name)[1].lower()}"
                if name in about:
                    self._describe(target.with_suffix(".json"), json.dumps(about[name]))
                with archive.open(name) as source, open(target, "wb") as out:
                    shutil.copyfileobj(source, out)

    @staticmethod
    def _describe(file: Path, metadata: Optional[str]) -> None:
        if not metadata:
            return
        try:
            data: Any = json.loads(metadata if metadata.startswith("{") else unquote(metadata))
        except ValueError:
            return
        file.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
