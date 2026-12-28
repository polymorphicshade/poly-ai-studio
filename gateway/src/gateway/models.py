"""The model files on the disk: ``<models>/<service id>/...``, and the folders for your own (``own_models`` in a service.json).

A model is what can be deleted by itself: a file with its preview and settings, all parts of a split file, a folder that only
works as a whole, or a repository in Hugging Face's cache. In there, files are links to ``blobs``, which revisions share. A
repository of GGUF files has the same model in several sizes, so each of them is a model of its own.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Optional

from .services import Place, Service

WEIGHTS = {".safetensors", ".sft", ".gguf", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".pkl", ".t7", ".h5", ".msgpack"}
UNFINISHED = {".part", ".incomplete"}
SKIP = {"compiled", "triton", "numba", "ffmpeg", ".locks", "__pycache__"}  # no models, though some files look like it
SHARD = re.compile(r"-\d{5}-of-\d{5}$")
FRESH = 120  # seconds: an unfinished file that changed since is still being downloaded


@dataclass(frozen=True)
class Model:
    path: str                           # below the models folder, with slashes
    name: str
    source: str                         # the repository, or the folder it is in
    service: str
    kind: str                           # file, folder, repository or unfinished
    own: bool                           # it is in a folder for your own, so nothing downloads it again
    size: int
    modified: float
    weights: tuple[Path, ...]
    extras: tuple[Path, ...] = ()       # what goes with it: previews, settings, unfinished downloads
    whole: Optional[Path] = None        # the folder that is this model and nothing else
    cache: Optional[Path] = None        # the repository's folder in Hugging Face's cache

    def files(self) -> list[Path]:
        """What a download of it has."""
        return [f for f in (*self.weights, *(() if self.cache else self.extras)) if _suffix(f.name) not in UNFINISHED]

    def is_downloading(self) -> bool:
        def fresh(file: Path) -> bool:
            try:
                return file.suffix in UNFINISHED and time.time() - file.stat().st_mtime < FRESH
            except OSError:
                return False

        return any(fresh(f) for f in (*self.weights, *self.extras))


def _suffix(name: str) -> str:
    return os.path.splitext(name)[1].lower()


def _label(name: str) -> str:
    """The same for all parts of a split file."""
    stem, suffix = os.path.splitext(name)
    return SHARD.sub("", stem) + suffix


def _measure(files: Iterable[Path]) -> tuple[int, float]:
    """The size on the disk and the last change. Several links to one file count once."""
    stats = {}
    for file in files:
        try:
            stats[file.resolve()] = file.stat()
        except OSError:  # a link that leads nowhere, or it was deleted just now
            continue
    return sum(s.st_size for s in stats.values()), max((s.st_mtime for s in stats.values()), default=0.0)


def _is_model(folder: Path) -> bool:
    """Whether a folder only works as a whole, as diffusers and transformers save their models."""
    if (folder / "model_index.json").is_file():
        return True
    try:
        config = json.loads((folder / "config.json").read_text(encoding="utf-8"))
        suffixes = {_suffix(p.name) for p in folder.iterdir()}
    except (OSError, ValueError):
        return False
    return isinstance(config, dict) and bool(config.keys() & {"architectures", "model_type", "_class_name"}) and ".gguf" not in suffixes and bool(suffixes & WEIGHTS)


class Models:
    def __init__(self, root: Path, services: Mapping[str, Service]):
        self.root, self.services = root, services
        self.places: dict[str, tuple[Service, Place]] = {p.folder: (s, p) for s in services.values() for p in s.own_models}

    # ------------------------------------------------------------------ finding

    def find(self, service: Optional[str] = None, search: str = "") -> list[Model]:
        words = search.lower().split()
        return [m for s in self.services.values() if service in (None, s.id) for m in self._scan(s)
                if all(word in f"{m.path} {m.source} {m.name}".lower() for word in words)]

    def pick(self, paths: Iterable[str]) -> tuple[list[Model], list[str]]:
        """The models with these paths, and the paths that aren't there. Only what is listed can be picked."""
        wanted = list(dict.fromkeys(paths))
        there = {m.path: m for m in self.find()}
        return [there[p] for p in wanted if p in there], [p for p in wanted if p not in there]

    def _scan(self, service: Service) -> Iterator[Model]:
        bases = [service.id, *(p.folder for p in service.own_models if not p.folder.startswith(f"{service.id}/"))]
        for base in bases:
            for folder, dirs, names in os.walk(self.root / base):
                here = Path(folder)
                for name in sorted(dirs):
                    if name in SKIP:
                        dirs.remove(name)
                    elif name.startswith("models--"):
                        dirs.remove(name)
                        yield from self._repository(service, here / name)
                    elif _is_model(here / name):
                        dirs.remove(name)
                        files = [p for p in (here / name).rglob("*") if p.is_file()]
                        yield self._model(service, here / name, "folder", files, whole=here / name)
                yield from self._loose(service, here, names)

    def _model(self, service: Service, at: Path, kind: str, weights: Iterable[Path], extras: Iterable[Path] = (), name: str = "", source: Optional[str] = None,
               **more) -> Model:
        path = at.relative_to(self.root).as_posix()
        weights, extras = tuple(sorted(weights)), tuple(sorted(extras))
        size, modified = _measure((*weights, *extras))
        own = any(path.startswith(f"{p.folder}/") for p in service.own_models)
        if source is None:
            source = at.parent.relative_to(self.root).as_posix().removeprefix(service.id).lstrip("/")
        return Model(path, name or at.name, source, service.id, kind, own, size, modified, weights, extras, **more)

    def _loose(self, service: Service, here: Path, names: list[str]) -> Iterator[Model]:
        """The model files directly in a folder."""
        groups: dict[str, list[str]] = {}
        rest = []
        for name in sorted(names):
            if _suffix(name) in UNFINISHED:
                yield self._model(service, here / name, "unfinished", [here / name])
            elif _suffix(name) in WEIGHTS:
                groups.setdefault(_label(name), []).append(name)
            else:
                rest.append(name)
        extras: dict[str, list[Path]] = {}
        for name in rest:  # a.preview.png and a.json belong to a.safetensors, but a.v2.json to a.v2.safetensors if there is one
            stems = {label: os.path.splitext(label)[0] for label in groups}
            longest = max((len(s) for s in stems.values() if name.startswith(f"{s}.")), default=0)
            owners = [label for label, s in stems.items() if len(s) == longest and name.startswith(f"{s}.")]
            if len(owners) == 1:
                extras.setdefault(owners[0], []).append(here / name)
        for label, files in groups.items():
            at = here / (files[0] if len(files) == 1 else label)
            yield self._model(service, at, "file", [here / f for f in files], extras.get(label, ()))

    def _repository(self, service: Service, folder: Path) -> Iterator[Model]:
        """A repository in Hugging Face's cache."""
        repo = folder.name.removeprefix("models--").replace("--", "/")
        ggufs: dict[str, list[Path]] = {}
        rest, used = [], set()
        for file in (folder / "snapshots").rglob("*"):
            if file.is_dir() and not file.is_symlink():
                continue
            used.add(file.resolve())
            name = Path(*file.relative_to(folder / "snapshots").parts[1:])  # without the revision
            if _suffix(name.name) == ".gguf":
                ggufs.setdefault(_label(name.as_posix()), []).append(file)
            else:
                rest.append(file)
        for label, files in ggufs.items():
            yield self._model(service, folder / label, "file", files, name=label.rpartition("/")[2], source=repo, cache=folder)
        blobs = folder / "blobs"
        unused = [p for p in blobs.iterdir() if p.resolve() not in used] if blobs.is_dir() else []
        if rest or unused:
            yield self._model(service, folder, "repository" if rest else "unfinished", rest, unused, name=repo, source="Hugging Face", cache=folder,
                              whole=None if ggufs else folder)

    # ------------------------------------------------------------------ changing

    def delete(self, models: Iterable[Model]) -> tuple[list[Model], dict[str, str]]:
        """Returns the deleted ones, and {path: why} of those that couldn't be."""
        deleted, failed = [], {}
        for model in models:
            if model.is_downloading():
                failed[model.path] = "It is being downloaded"
                continue
            try:
                self._remove(model)
                deleted.append(model)
            except OSError as e:
                failed[model.path] = e.strerror or str(e)
        return deleted, failed

    @staticmethod
    def _remove(model: Model) -> None:
        if model.whole:
            return shutil.rmtree(model.whole)
        blobs = {f.resolve() for f in model.weights if f.is_symlink()} if model.cache else set()
        for file in (*model.weights, *model.extras):
            file.unlink(missing_ok=True)
        if model.cache:
            left = [p for p in (model.cache / "snapshots").rglob("*") if p.is_symlink() or p.is_file()]
            for blob in blobs - {p.resolve() for p in left}:
                if blob.is_relative_to((model.cache / "blobs").resolve()):
                    blob.unlink(missing_ok=True)
            if not left and not any((model.cache / "blobs").glob("*")):
                shutil.rmtree(model.cache)

    def target(self, path: str) -> tuple[Path, Place]:
        """Where a new file goes. Only the folders for your own models take any; ValueError says what is wrong."""
        folder, _, name = path.rpartition("/")
        if folder not in self.places:
            raise ValueError(f"Models can only be added to {', '.join(self.places)}")
        place = self.places[folder][1]
        if name.startswith(".") or re.search(r'[\x00-\x1f\\:*?"<>|]', name) or len(name.encode()) > 200:
            raise ValueError("This file name can't be used")
        if _suffix(name) not in place.types:
            raise ValueError(f"{place.name} must be {' or '.join(place.types)} files")
        return self.root / folder / name, place
