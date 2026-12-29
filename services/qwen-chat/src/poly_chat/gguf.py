"""Reads what is at the start of a GGUF file: the metadata, and which weights it has (not the weights themselves)."""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any, BinaryIO

# value type -> struct format
SCALARS = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}
STRING, ARRAY = 8, 9


def _read(f: BinaryIO, fmt: str) -> Any:
    size = struct.calcsize("<" + fmt)
    data = f.read(size)
    if len(data) != size:
        raise ValueError("the file is cut off")
    return struct.unpack("<" + fmt, data)[0]


def _skip(f: BinaryIO, kind: int) -> None:
    if kind == STRING:
        f.seek(_read(f, "Q"), 1)
    elif kind == ARRAY:
        inner, count = _read(f, "I"), _read(f, "Q")
        if inner in SCALARS:
            f.seek(count * struct.calcsize("<" + SCALARS[inner]), 1)
        else:
            for _ in range(count):
                _skip(f, inner)
    else:
        f.seek(struct.calcsize("<" + SCALARS[kind]), 1)


def _text(f: BinaryIO) -> str:
    return f.read(_read(f, "Q")).decode("utf-8", "replace")


def _head(f: BinaryIO) -> tuple[int, dict[str, Any]]:
    """The number of tensors, and the metadata. Afterwards, the list of the tensors comes next."""
    if f.read(4) != b"GGUF":
        raise ValueError("not a GGUF file")
    _read(f, "I")  # version
    tensors, found = _read(f, "Q"), {}
    for _ in range(_read(f, "Q")):
        key, kind = _text(f), _read(f, "I")
        if kind == STRING:
            found[key] = _text(f)
        elif kind in SCALARS:
            found[key] = _read(f, SCALARS[kind])
        elif kind == ARRAY:
            _skip(f, kind)
        else:
            raise ValueError(f"unknown value type {kind}")
    return tensors, found


def read_metadata(path: Path) -> dict[str, Any]:
    """The file's numbers and strings by key. Lists (such as the vocabulary) are left out."""
    with open(path, "rb", buffering=1024 * 1024) as f:
        return _head(f)[1]


def read_weights(path: Path) -> dict[str, int]:
    """How many bytes each tensor in the file takes, by its name."""
    with open(path, "rb", buffering=1024 * 1024) as f:
        count, meta = _head(f)
        places = []
        for _ in range(count):
            name = _text(f)
            f.seek(8 * _read(f, "I") + 4, 1)  # its shape and type
            places.append((_read(f, "Q"), name))
        align = meta.get("general.alignment") or 32
        end = path.stat().st_size - (f.tell() + align - 1) // align * align
    places.sort()
    # One begins where the one before it ends.
    return {name: after - start for (start, name), (after, _) in zip(places, places[1:] + [(end, "")])}


def has_draft_head(path: Path) -> bool:
    """Whether the model has its own multi-token prediction (MTP) layers, which speed up generation."""
    meta = read_metadata(path)
    return bool(meta.get(f"{meta.get('general.architecture')}.nextn_predict_layers"))
