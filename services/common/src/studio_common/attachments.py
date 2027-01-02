"""Files that come with a request: pictures, PDFs and any kind of text file, as a model can read them.

Pages of a PDF without text (scans) become pictures."""

from __future__ import annotations

import asyncio
import io
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

import pypdfium2 as pdfium
from fastapi import Depends, Header, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

from .agent import image, text

MAX_FILES = 8
MAX_FILE = 100 * 2**20  # bytes, unless the gateway says something else: it is one of AI Studio's settings
MOST_TEXT = 120_000     # characters in all files together: about half of what the local model holds
MOST_PICTURES = 8       # that are attached as such
PICTURE_SIZE = 1280     # pixels on the longer side
SCAN_SIZE = 1600        # small print stays readable
SCAN_TEXT = 7_000       # as much text as takes the room of a scan
MIN_PAGE_TEXT = 20      # characters; a page with less is taken for a scan

_pdfium = threading.Lock()  # PDFium can't do two things at once


class AttachmentError(ValueError):
    """The file can't be used. The message is for people."""

    def __init__(self, message: str, status: int = 415):
        super().__init__(message)
        self.status = status


@dataclass
class Attached:
    name: str
    parts: list[str | bytes]    # text, and pictures as JPEG
    is_picture: bool = False    # it is one itself

    @property
    def size(self) -> int:
        """How much room it takes, in characters."""
        return 0 if self.is_picture else sum(len(p) if isinstance(p, str) else SCAN_TEXT for p in self.parts)


def read_file(name: str, data: bytes) -> Attached:
    if not data:
        raise AttachmentError(f"{name} is empty", 400)
    if b"%PDF-" in data[:1024]:
        return Attached(name, _pdf(name, data))
    if (picture := _picture(data)) is not None:
        return Attached(name, [picture], True)
    content = _decode(data)
    if content is None:
        raise AttachmentError(f"{name} can't be read. Pictures, PDFs and text files (code, CSV, Markdown and so on) can be attached")
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    if not content.strip():
        raise AttachmentError(f"{name} is empty", 400)
    return Attached(name, [content])


def check(files: Sequence[Attached], sees: bool = True) -> None:
    """Whether a model can take all of them at once. ``sees``: whether it can see pictures."""
    if not sees and (blind := [f.name for f in files if any(isinstance(p, bytes) for p in f.parts)]):
        raise AttachmentError(f"The model that you chose can't see pictures, and there are some in {', '.join(blind)}", 422)
    if sum(f.is_picture for f in files) > MOST_PICTURES:
        raise AttachmentError(f"{MOST_PICTURES} pictures at most", 422)
    if (size := sum(f.size for f in files)) > MOST_TEXT:
        raise AttachmentError(f"That is too much at once: about {size:,} characters, and {MOST_TEXT:,} fit. Attach only the part that matters", 413)


def _largest(x_largest_attachment: Annotated[int | None, Header(ge=1, include_in_schema=False)] = None) -> int:
    return x_largest_attachment or MAX_FILE


Largest = Annotated[int, Depends(_largest)]  # for read_uploads(): how many bytes a file can have


def file_name(upload: UploadFile) -> str:
    """Only the name, whatever the browser sent, and nothing that breaks the line it is in."""
    name = Path((upload.filename or "file").replace("\\", "/")).name
    return re.sub(r"[\x00-\x1f\x7f<>\"]", " ", name).strip()[:120] or "file"


def too_large(name: str, largest: int) -> str:
    return f"{name} is too large ({largest // 2**20} MB at most, see AI Studio's settings)"


async def read_uploads(uploads: Sequence[UploadFile], sees: bool = True, most: int = MAX_FILES, largest: int = MAX_FILE) -> list[Attached]:
    if len(uploads) > most:
        raise AttachmentError(f"{most} files at most", 422)
    files = []
    for upload in uploads:
        name, data = file_name(upload), await upload.read(largest + 1)
        if len(data) > largest:
            raise AttachmentError(too_large(name, largest), 413)
        files.append(await asyncio.to_thread(read_file, name, data))
        check(files, sees)  # before the next one is read
    return files


def content(files: Sequence[Attached]) -> list[dict[str, Any]]:
    """As parts of a message."""
    out: list[dict[str, Any]] = []
    for file in files:
        if file.is_picture:
            out += [text(f"A picture from the user, for this request: {file.name}"), *(image(p) for p in file.parts if isinstance(p, bytes))]
            continue
        out.append(text(f'<file name="{file.name}">'))
        out += [text(part) if isinstance(part, str) else image(part) for part in file.parts]
        out.append(text("</file>"))
    return out


# ---------------------------------------------------------------------------- the kinds of files


def _picture(data: bytes) -> bytes | None:
    """As models take it; None if it isn't a picture."""
    try:
        opened = Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return None
    except Image.DecompressionBombError as e:
        raise AttachmentError("This picture is too large", 413) from e
    try:
        picture = ImageOps.exif_transpose(opened)
        picture.thumbnail((PICTURE_SIZE, PICTURE_SIZE))
        if "A" in picture.getbands() or "transparency" in picture.info:
            picture = picture.convert("RGBA")
            picture = Image.alpha_composite(Image.new("RGBA", picture.size, "white"), picture)
        out = io.BytesIO()
        picture.convert("RGB").save(out, "JPEG", quality=90)
        return out.getvalue()
    except (Image.DecompressionBombError, OSError, ValueError, SyntaxError) as e:
        raise AttachmentError("This picture is damaged and can't be read", 400) from e


def _decode(data: bytes) -> str | None:
    """The text, or None if this isn't a text file."""
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if re.search(rb"[\x00-\x08\x0e-\x1a\x1c-\x1f]", data):  # bytes that text doesn't have
        return None
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    return None


def _pdf(name: str, data: bytes) -> list[str | bytes]:
    with _pdfium:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as e:
            raise AttachmentError(f"{name} is protected with a password" if "password" in str(e).lower() else f"{name} is damaged and can't be read", 400) from e
        try:
            texts = [_page_text(pdf, i) for i in range(len(pdf))]
            scans = [i for i, said in enumerate(texts) if len(re.sub(r"\s", "", said)) < MIN_PAGE_TEXT]
            if sum(map(len, texts)) + SCAN_TEXT * len(scans) > MOST_TEXT:  # before the pictures are made
                raise AttachmentError(f"{name} is too long: {len(texts)} pages. Attach only the part that matters", 413)
            parts: list[str | bytes] = []
            for i, said in enumerate(texts):
                parts.append(f"[Page {i + 1}]\n{said}")
                if i in scans:
                    parts.append(_page_image(pdf, i))
        except pdfium.PdfiumError as e:
            raise AttachmentError(f"{name} is damaged and can't be read", 400) from e
        finally:
            pdf.close()
    if not parts:
        raise AttachmentError(f"{name} has no pages", 400)
    joined: list[str | bytes] = []
    for part in parts:
        if joined and isinstance(part, str) and isinstance(joined[-1], str):
            joined[-1] += "\n\n" + part
        else:
            joined.append(part)
    return joined


def _page_text(pdf: Any, index: int) -> str:
    page = pdf[index]
    text_page = page.get_textpage()
    try:
        # U+FFFE marks a word split at the end of a line.
        return text_page.get_text_bounded().replace("\r\n", "\n").replace("\ufffe", "-").strip()
    finally:
        text_page.close()
        page.close()


def _page_image(pdf: Any, index: int) -> bytes:
    page = pdf[index]
    try:
        picture = page.render(scale=SCAN_SIZE / max(page.get_size())).to_pil().convert("RGB")
    finally:
        page.close()
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=85)
    return out.getvalue()
