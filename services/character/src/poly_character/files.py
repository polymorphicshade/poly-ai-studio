"""Files that come in, go out and are kept."""

from __future__ import annotations

import io
import re
import time
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

from fastapi import HTTPException, UploadFile
from fastapi.responses import Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel

AVATAR_SIZE = 768
MAX_UPLOAD = 50 * 1024 * 1024


async def read_upload(upload: UploadFile) -> bytes:
    data = await upload.read(MAX_UPLOAD + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "The file is too large (50 MB at most)")
    return data


def as_file(name: str, kind: str, content: BaseModel) -> Response:
    """JSON that a browser saves as a file."""
    name = " ".join("".join(c for c in name if c.isalnum() or c in " -_").split())[:60] or kind
    return Response(content.model_dump_json(indent=2), media_type="application/json",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(f'{name}.{kind}.json')}"})


def avatar(data: bytes) -> bytes:
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.thumbnail((AVATAR_SIZE, AVATAR_SIZE))
        out = io.BytesIO()
        image.convert("RGBA" if "A" in image.getbands() or "transparency" in image.info else "RGB").save(out, "WEBP", quality=90)
        return out.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise HTTPException(400, "That file is not a picture that can be read") from e


def save_recording(folder: Path, speaker: dict[str, Any], message_id: int, text: str, wav: bytes) -> str:
    """In a folder per ``speaker``, with the words next to it, as the file manager shows them. Returns where, inside ``folder``."""
    slug = re.sub(r"[^\w-]+", "-", speaker["name"], flags=re.UNICODE).strip("-_")[:40] or "character"
    name = f"{slug}-{speaker['id'][:6]}/{time.strftime('%Y%m%d-%H%M%S')}-{message_id}"
    file = folder / f"{name}.wav"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(wav)
    file.with_suffix(".txt").write_text(text, encoding="utf-8")
    return f"{name}.wav"


def delete_recordings(folder: Path, names: Iterable[str]) -> None:
    for name in names:
        file = folder / name
        file.unlink(missing_ok=True)
        file.with_suffix(".txt").unlink(missing_ok=True)
        if file.parent.is_dir() and not any(file.parent.iterdir()):
            file.parent.rmdir()
