import io

import pytest
from PIL import Image

from studio_common import attachments
from studio_common.attachments import Attached, AttachmentError, check, content, read_file


def picture(size=(40, 30), kind="PNG", mode="RGB"):
    out = io.BytesIO()
    Image.new(mode, size, "red").save(out, kind)
    return out.getvalue()


def pdf(*pages: str) -> bytes:
    """The smallest PDF with a text on each page; an empty one looks like a scan."""
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"", b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    kids = []
    for said in pages:
        stream = f"BT /F1 12 Tf 20 100 Td ({said}) Tj ET".encode() if said else b""
        objects.append(b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream))
        objects.append(b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 400 200]/Resources<</Font<</F1 3 0 R>>>>/Contents %d 0 R>>" % len(objects))
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<</Type/Pages/Kids[%s]/Count %d>>" % (b" ".join(kids), len(kids))
    out, places = b"%PDF-1.4\n", []
    for i, body in enumerate(objects, 1):
        places.append(len(out))
        out += b"%d 0 obj%s endobj\n" % (i, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % p for p in places)
    return out + b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, start)


def test_text_files():
    assert read_file("a.py", "x = 1\r\nä".encode()) == Attached("a.py", ["x = 1\nä"])
    assert read_file("a.txt", "ä".encode("utf-16")).parts == ["ä"] and read_file("a.csv", "ä".encode("cp1252")).parts == ["ä"]
    for data, status in ((b"", 400), (b" \n", 400), (b"MZ\x00\x01", 415)):
        with pytest.raises(AttachmentError) as e:
            read_file("a.exe", data)
        assert e.value.status == status and "a.exe" in str(e.value)


def test_pictures():
    file = read_file("a.png", picture((4000, 2000), mode="RGBA"))
    [jpeg] = file.parts
    assert file.is_picture and Image.open(io.BytesIO(jpeg)).size == (1280, 640) and Image.open(io.BytesIO(jpeg)).format == "JPEG"
    kinds = [b["type"] for b in content([file, Attached("a.txt", ["hello"])])]
    assert kinds == ["text", "image", "text", "text", "text"]


def test_pdfs():
    file = read_file("a.pdf", pdf("The first page has some text", "", "And so has the last one"))
    first, scan, last = file.parts
    assert "[Page 1]\nThe first page has some text" in first and "[Page 2]" in first and Image.open(io.BytesIO(scan)).width == 1600 and "[Page 3]\nAnd so has" in last
    assert not file.is_picture and file.size > attachments.SCAN_TEXT
    with pytest.raises(AttachmentError, match="damaged"):
        read_file("a.pdf", b"%PDF-1.4 nothing")


def test_limits():
    long, seen = Attached("long.txt", ["x" * 70_000]), Attached("a.png", [b"jpeg"], True)
    check([long, seen])
    for files, sees, status in (([long, long], True, 413), ([seen] * 9, True, 422), ([seen], False, 422), ([Attached("scan.pdf", ["[Page 1]", b"jpeg"])], False, 422)):
        with pytest.raises(AttachmentError) as e:
            check(files, sees)
        assert e.value.status == status


def test_the_largest_file():
    """The gateway says it with each request."""
    from fastapi import FastAPI, File, UploadFile
    from fastapi.responses import JSONResponse
    from fastapi.testclient import TestClient

    app = FastAPI()
    app.add_exception_handler(AttachmentError, lambda _, e: JSONResponse({"detail": str(e)}, e.status))

    @app.post("/")
    async def take(largest: attachments.Largest, files: list[UploadFile] = File([])):
        return [f.name for f in await attachments.read_uploads(files, largest=largest)]

    with TestClient(app) as client:
        files = [("files", ("a.txt", b"x" * 2**20)), ("files", ("b.txt", b"x"))]
        assert client.post("/", files=files).json() == client.post("/", files=files, headers={"X-Largest-Attachment": str(2**20)}).json() == ["a.txt", "b.txt"]
        r = client.post("/", files=files, headers={"X-Largest-Attachment": str(2**20 - 1)})
        assert r.status_code == 413 and "a.txt" in r.json()["detail"]
