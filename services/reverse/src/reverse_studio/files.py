"""Files in folders that an agent writes to. It can put links there that lead out of them, and things that aren't files: neither is followed."""

from __future__ import annotations

import os
import shutil
import stat
import uuid
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO

MAX_FILE = 500 * 2**20  # bytes
MOST = 1000  # files in a list
DULL = {".git", ".venv", "node_modules", "__pycache__"}  # folders that nobody wants to see
ANCHORED = os.open in os.supports_dir_fd and hasattr(os, "fwalk")  # not on Windows, where only the tests run


class NotFound(LookupError):
    pass


class TooLarge(ValueError):
    pass


def listed(folder: Path) -> list[dict[str, Any]]:
    """All files in there, sorted by their names."""
    found: list[dict[str, Any]] = []
    walk = os.fwalk(folder, follow_symlinks=False) if ANCHORED else ((*w, None) for w in os.walk(folder))
    for place, folders, names, at in walk:
        folders[:] = sorted(f for f in folders if f not in DULL)
        for name in sorted(names):
            try:
                info = os.stat(name, dir_fd=at, follow_symlinks=False) if ANCHORED else os.lstat(Path(place, name))
            except OSError:  # it is gone again
                continue
            path = Path(place, name).relative_to(folder).as_posix()
            if stat.S_ISREG(info.st_mode) and not any("\ud800" <= c <= "\udfff" for c in path):  # those aren't in any text that can be sent
                found.append({"path": path, "size": info.st_size, "time": info.st_mtime})
        if len(found) >= MOST:
            break
    return sorted(found[:MOST], key=lambda f: f["path"])


def _steps(path: str) -> tuple[str, ...]:
    steps = PurePosixPath(path).parts
    if not steps or "\0" in path or "\\" in path or any(s in ("/", "..") or ":" in s and not ANCHORED for s in steps):
        raise NotFound("No such file")
    return steps


def opened(folder: Path, path: str) -> BinaryIO:
    """A file in there, to read."""
    *folders, name = _steps(path)
    try:
        if ANCHORED:
            at = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                for step in folders:
                    inner = os.open(step, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
                    os.close(at)
                    at = inner
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=at)  # opening a pipe would wait for somebody to write
            finally:
                os.close(at)
        else:
            steps = (*folders, name)
            if any(folder.joinpath(*steps[:n]).is_symlink() for n in range(1, len(steps) + 1)):
                raise NotFound("No such file")
            fd = os.open(folder.joinpath(*steps), os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except OSError as e:
        raise NotFound("No such file") from e
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise NotFound("No such file")
    return os.fdopen(fd, "rb")


def chunks(file: BinaryIO, size: int) -> Iterator[bytes]:
    """Exactly that much, although it may be growing."""
    with file:
        while size > 0 and (data := file.read(min(size, 2**20))):
            size -= len(data)
            yield data


def stored(folder: Path, name: str, source: BinaryIO) -> str:
    """Only for folders that no agent can write to. Returns the name: one that is taken gets a number."""
    part = folder / f".{uuid.uuid4().hex}.part"
    try:
        with open(part, "xb") as f:
            while data := source.read(2**20):
                f.write(data)
                if f.tell() > MAX_FILE:
                    raise TooLarge(f"{name} is too large: {MAX_FILE // 2**20} MB at most. Larger files can be copied into the folder on the server")
        part.chmod(0o644)
        stem, dot, end = name.rpartition(".") if "." in name else (name, "", "")
        free = next(n for n in (name, *(f"{stem}-{i}{dot}{end}" for i in range(2, 10_000))) if not (folder / n).exists())
        part.rename(folder / free)
        return free
    finally:
        part.unlink(missing_ok=True)


def deleted(folder: Path, path: str) -> None:
    """Only for folders that no agent can write to. Folders that are empty then go, too."""
    opened(folder, path).close()
    steps = _steps(path)
    folder.joinpath(*steps).unlink()
    for n in range(len(steps) - 1, 0, -1):
        try:
            folder.joinpath(*steps[:n]).rmdir()
        except OSError:
            return


def remove(folder: Path) -> None:
    """Once no agent is working in there any more. Folders that it has made unchangeable couldn't be emptied."""
    for place, folders, _ in os.walk(folder):
        for name in folders:
            if not (inner := Path(place, name)).is_symlink():
                inner.chmod(0o700)
    if folder.exists():
        shutil.rmtree(folder)
