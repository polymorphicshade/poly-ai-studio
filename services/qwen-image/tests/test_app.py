"""End-to-end tests over the mock variant: engine, HTTP API and CLI, with no model download."""

import io
import json
import os
import threading

os.environ["QWEN_IMAGE_ENABLE_MOCK"] = "1"
os.environ["QWEN_IMAGE_MOCK_DELAY"] = "0"

import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from qwen_image import selection as sel
from qwen_image.api import create_app
from qwen_image.cli import main as cli_main
from qwen_image.engine import Engine, Options
from qwen_image.jobs import JobManager
from qwen_image.preview import output_dims


def make_image(size=(640, 480), color=(40, 120, 200)):
    img = Image.new("RGB", size, color)
    ImageDraw.Draw(img).ellipse([200, 150, 400, 350], fill=(250, 200, 30))
    return img


def png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


@pytest.fixture
def engine():
    return Engine("mock")


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(Engine("mock"), tmp_path / "outputs"))


# ---------------------------------------------------------------- selection


def test_build_mask_unions_sources():
    size = (100, 100)
    m = sel.build_mask(size, polygons=[[(0, 0), (10, 0), (10, 10)]], boxes=[[50, 50, 60, 60]])
    assert m.getpixel((55, 55)) == 255 and m.getpixel((8, 2)) == 255 and m.getpixel((30, 30)) == 0
    assert sel.build_mask(size) is None


def test_mask_from_rgba_uses_alpha():
    painted = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    ImageDraw.Draw(painted).rectangle([10, 10, 20, 20], fill=(255, 255, 255, 255))
    m = sel.mask_from_image(painted, (50, 50))
    assert m.getpixel((15, 15)) == 255 and m.getpixel((40, 40)) == 0


def test_annotate_draws_outline_outside_selection():
    img = make_image()
    mask = sel.mask_from_boxes([[100, 100, 200, 200]], img.size)
    out = sel.annotate(img, mask)
    assert out.getpixel((98, 150))[:3] == (255, 0, 0)  # just outside the box
    assert out.getpixel((150, 150))[:3] == img.getpixel((150, 150))  # inside untouched


# ---------------------------------------------------------------- engine


def test_generate(engine):
    r = engine.generate("a fox", opts=Options(width=512, height=384, seed=7, num_images=2))
    assert len(r.images) == 2 and r.images[0].size == (512, 384) and r.seed == 7
    assert r.images[0].mode == "RGB"


def test_generate_transparent(engine):
    r = engine.generate("a sticker", opts=Options(width=256, height=256, transparent=True))
    assert r.images[0].mode == "RGBA" and sel.has_transparency(r.images[0])
    assert r.prompt.startswith("This is an RGBA image with transparency.")


def test_edit_masked_keeps_outside(engine):
    img = make_image()
    mask = sel.mask_from_boxes([[300, 200, 400, 300]], img.size)
    r = engine.edit(img, "make it red", mask, opts=Options(seed=1))
    out = r.images[0]
    assert out.size == img.size
    assert out.getpixel((10, 10)) == img.getpixel((10, 10))
    assert "outlined in red" in r.prompt


def test_combine_requires_two(engine):
    with pytest.raises(ValueError):
        engine.combine([make_image()], "x")
    r = engine.combine([make_image(), make_image(color=(0, 0, 0))], "both together", opts=Options(resolution=512))
    assert r.images[0].size == (640, 480)  # Auto: the last image's exact size


@pytest.mark.parametrize("method", ["model", "mask"])
def test_isolate_removes_everything_outside_selection(engine, method):
    img = make_image()
    poly = [(180, 130), (420, 130), (420, 370), (180, 370)]
    mask = sel.mask_from_polygons([poly], img.size)
    r = engine.isolate(img, mask, "the yellow ball", method=method, keep_canvas=True)
    out = r.images[0]
    assert out.mode == "RGBA" and out.size == img.size
    assert out.getpixel((20, 20))[3] == 0  # background removed
    assert out.getpixel((300, 250))[3] > 200  # subject kept
    assert out.getpixel((300, 250))[:3] == img.getpixel((300, 250))  # original colours restored


def test_isolate_trims_when_not_keeping_canvas(engine):
    img = make_image()
    mask = sel.mask_from_boxes([[250, 200, 350, 300]], img.size)
    out = engine.isolate(img, mask, method="mask").images[0]
    assert out.width < 200 and out.height < 200


# ---------------------------------------------------------------- API


def test_api_models(client):
    data = client.get("/api/models").json()
    assert any(v["name"] == "mock" for v in data["variants"])
    assert any(v["name"].startswith("gguf-") for v in data["variants"])


def _done(client, resp):
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["status"] == "done", job
    return job


def test_api_generate_and_fetch_image(client):
    job = _done(client, client.post("/api/generate", data={"prompt": "a fox", "width": "512", "height": "512", "variant": "mock", "wait": "true"}))
    img = Image.open(io.BytesIO(client.get(job["images"][0]).content))
    assert img.size == (512, 512)
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "done"


def test_api_edit_with_selection_json(client):
    data = {"prompt": "add a hat", "selection": json.dumps({"boxes": [[10, 10, 100, 100]]}), "variant": "mock", "wait": "true"}
    job = _done(client, client.post("/api/edit", data=data, files={"image": ("in.png", png(make_image()), "image/png")}))
    assert job["params"]["masked"] is True


def test_api_combine(client):
    files = [("images", ("a.png", png(make_image()), "image/png")), ("images", ("b.png", png(make_image()), "image/png"))]
    _done(client, client.post("/api/combine", data={"prompt": "together", "variant": "mock", "wait": "true"}, files=files))


def test_api_isolate_with_mask_upload(client):
    img = make_image()
    mask = sel.mask_from_boxes([[180, 130, 420, 370]], img.size)
    files = {"image": ("in.png", png(img), "image/png"), "mask": ("m.png", png(mask), "image/png")}
    job = _done(client, client.post("/api/isolate", data={"description": "ball", "variant": "mock", "wait": "true"}, files=files))
    out = Image.open(io.BytesIO(client.get(job["images"][0]).content))
    assert out.mode == "RGBA"


def test_api_isolate_requires_selection(client):
    r = client.post("/api/isolate", data={"variant": "mock"}, files={"image": ("in.png", png(make_image()), "image/png")})
    assert r.status_code == 400


def test_api_rejects_unknown_variant(client):
    r = client.post("/api/generate", data={"prompt": "x", "variant": "nope"})
    assert r.status_code == 400


def test_api_cancel_queued_job(tmp_path):
    os.environ["QWEN_IMAGE_MOCK_DELAY"] = "0.05"
    try:
        c = TestClient(create_app(Engine("mock"), tmp_path))
        first = c.post("/api/generate", data={"prompt": "slow", "steps": "40", "variant": "mock"}).json()
        second = c.post("/api/generate", data={"prompt": "queued", "variant": "mock"}).json()
        cancelled = c.delete(f"/api/jobs/{second['id']}").json()
        assert cancelled["status"] == "cancelled"
        c.delete(f"/api/jobs/{first['id']}")
        assert c.get(f"/api/jobs/{first['id']}?wait=true").json()["status"] == "cancelled"
    finally:
        os.environ["QWEN_IMAGE_MOCK_DELAY"] = "0"


# ---------------------------------------------------------------- CLI


def test_cli_generate_and_isolate(tmp_path):
    out = tmp_path / "gen.png"
    assert cli_main(["generate", "-p", "a fox", "-m", "mock", "--width", "256", "--height", "256", "-o", str(out)]) == 0
    assert Image.open(out).size == (256, 256)

    src = tmp_path / "src.png"
    make_image().save(src)
    cut = tmp_path / "cut.png"
    assert cli_main(["isolate", "-i", str(src), "-m", "mock", "--polygon", "180,130 420,130 420,370 180,370", "-o", str(cut)]) == 0
    assert Image.open(cut).mode == "RGBA"


def test_cli_edit_and_combine(tmp_path):
    src = tmp_path / "src.png"
    make_image().save(src)
    assert cli_main(["edit", "-i", str(src), "-p", "night", "-m", "mock", "--box", "0,0,100,100", "-o", str(tmp_path / "e.png")]) == 0
    assert cli_main(["combine", "-i", str(src), "-i", str(src), "-p", "two", "-m", "mock", "-n", "2", "-o", str(tmp_path / "c.png")]) == 0
    assert (tmp_path / "c_1.png").exists() and (tmp_path / "c_2.png").exists()


# ---------------------------------------------------------------- ControlNet (mock pipeline; no weights)


def test_render_pose_draws_skeleton():
    from qwen_image.annotators import render_pose, template_pose

    img = render_pose(template_pose(384, 512), 384, 512)
    assert img.size == (384, 512) and img.getbbox() is not None
    assert img.getpixel((0, 0)) == (0, 0, 0)


def test_api_controlnet_render_pose(client):
    from qwen_image.annotators import template_pose

    r = client.post("/api/controlnet/pose/render", json={"pose": template_pose(), "width": 300, "height": 400})
    assert r.status_code == 200 and Image.open(io.BytesIO(r.content)).size == (300, 400)
    assert client.post("/api/controlnet/pose/render", json={"pose": {"people": "x"}}).status_code == 400


def test_api_controlnet_with_pose_returns_control_map(client):
    from qwen_image.annotators import template_pose

    data = {"prompt": "a knight", "control_type": "pose", "pose": json.dumps(template_pose(768, 1024)),
            "resolution": "512", "variant": "mock", "wait": "true"}
    job = _done(client, client.post("/api/controlnet", data=data))
    out = Image.open(io.BytesIO(client.get(job["images"][0]).content))
    assert out.width < out.height  # follows the pose canvas aspect (3:4)
    cmap = Image.open(io.BytesIO(client.get(job["extras"]["control"]).content))
    assert cmap.size == out.size


def test_api_controlnet_references_get_tagged(client):
    files = [("control", ("c.png", png(Image.new("RGB", (512, 512))), "image/png")),
             ("references", ("r.png", png(make_image()), "image/png"))]
    job = _done(client, client.post("/api/controlnet", data={"prompt": "dancing", "variant": "mock", "wait": "true"}, files=files))
    assert "<image1>" in job["prompt"] and job["info"]["strength"] == 0.8


def test_api_controlnet_needs_a_signal(client):
    assert client.post("/api/controlnet", data={"prompt": "x", "variant": "mock"}).status_code == 400
    bad = client.post("/api/controlnet", data={"prompt": "x", "variant": "mock", "pose": "{nope"})
    assert bad.status_code == 400


def test_api_controlnet_detect_canny(client):
    job = _done(client, client.post("/api/controlnet/detect", data={"control_type": "canny", "wait": "true"},
                                    files={"image": ("in.png", png(make_image()), "image/png")}))
    edges = Image.open(io.BytesIO(client.get(job["images"][0]).content))
    assert edges.size == (640, 480) and edges.getbbox() is not None


# ---------------------------------------------------------------- auto selection (mock engine: colour stand-in for SAM)


def test_segmenter_colour_selects_clicked_region():
    from qwen_image.segment import Segmenter

    seg = Segmenter("mock")
    mask, info = seg.segment(make_image(), [[300, 250]])
    assert mask.getbbox() == (200, 150, 401, 351)  # the yellow ball
    cut, _ = seg.segment(make_image(), [[300, 250], [20, 20]], [1, 0])
    assert cut.getbbox() == mask.getbbox()
    with pytest.raises(ValueError):
        seg.segment(make_image(), [[1, 1]], [0])
    with pytest.raises(ValueError):
        seg.segment(make_image(), [[1, 1]], [1, 1])


def test_api_segment_and_image_id_reuse(client):
    files = {"image": ("in.png", png(make_image()), "image/png")}
    r = client.post("/api/segment", data={"points": "[[300, 250]]"}, files=files)
    assert r.status_code == 200, r.text
    mask = Image.open(io.BytesIO(r.content))
    assert mask.mode == "L" and mask.getbbox() == (200, 150, 401, 351)
    assert r.headers["X-Bbox"] == "200,150,401,351"
    image_id = r.headers["X-Image-Id"]

    # A second click refers to the image by id; the background point selects the background.
    r = client.post("/api/segment", data={"image_id": image_id, "points": "[[10, 10]]", "output": "alpha"})
    assert r.status_code == 200, r.text
    alpha = Image.open(io.BytesIO(r.content))
    assert alpha.mode == "RGBA" and alpha.getpixel((10, 10))[3] == 255 and alpha.getpixel((300, 250))[3] == 0

    assert client.post("/api/segment", data={"image_id": "nope", "points": "[[1, 1]]"}).status_code == 404
    assert client.post("/api/segment", data={"points": "[[1, 1]]"}).status_code == 400
    bad = client.post("/api/segment", data={"image_id": image_id, "points": "[[1, 1]]", "labels": "[0]"})
    assert bad.status_code == 400


def test_api_isolate_with_auto_selected_point(client):
    files = {"image": ("in.png", png(make_image()), "image/png")}
    data = {"selection": json.dumps({"points": [[300, 250]]}), "method": "mask", "keep_canvas": "true", "variant": "mock", "wait": "true"}
    job = _done(client, client.post("/api/isolate", data=data, files=files))
    out = Image.open(io.BytesIO(client.get(job["images"][0]).content))
    assert out.getpixel((300, 250))[3] == 255 and out.getpixel((20, 20))[3] == 0


def test_api_models_lists_segmenter(client):
    assert client.get("/api/models").json()["segment"]["repo"] == "mock"


def test_cli_segment_and_point_selection(tmp_path):
    src = tmp_path / "src.png"
    make_image().save(src)
    mask = tmp_path / "mask.png"
    assert cli_main(["segment", "-i", str(src), "--point", "300,250", "--method", "color", "-o", str(mask)]) == 0
    assert Image.open(mask).getbbox() == (200, 150, 401, 351)
    cut = tmp_path / "cut.png"
    assert cli_main(["isolate", "-i", str(src), "-m", "mock", "--point", "300,250", "--method", "mask", "-o", str(cut)]) == 0
    assert Image.open(cut).size[0] < 220


# ---------------------------------------------------------------- upscale (mock: bicubic stand-in for the SR model)


def test_upscale_target_size_and_passes():
    from qwen_image.upscale import plan_passes, target_size

    assert target_size((640, 480), scale=2.5) == (1600, 1200)
    assert target_size((640, 480), width=1920) == (1920, 1440)
    assert target_size((640, 480), width=1920, height=1080) == (1440, 1080)  # fitted inside
    with pytest.raises(ValueError):
        target_size((640, 480))
    with pytest.raises(ValueError):
        target_size((4000, 3000), scale=10)  # over 16384 px
    assert plan_passes((1000, 750), (2500, 1875), 4) == [(1000, 750)]
    assert plan_passes((1000, 750), (10000, 7500), 4) == [(1000, 750), (2500, 1875)]
    assert plan_passes((1000, 750), (500, 375), 4) == []


def test_engine_upscale_by_factor_keeps_alpha(engine):
    img = make_image((200, 100)).convert("RGBA")
    img.putalpha(Image.new("L", img.size, 128))
    r = engine.upscale(img, scale=2.5, tile=64)
    out = r.images[0]
    assert out.size == (500, 250) and out.mode == "RGBA" and out.getpixel((10, 10))[3] == 128
    assert r.info["passes"] == 1 and r.info["enhance"] is False
    r = engine.upscale(make_image((64, 48)), scale=10, tile=64)
    assert r.images[0].size == (640, 480) and r.info["passes"] == 2 and r.images[0].mode == "RGB"


def test_engine_upscale_enhance_runs_qwen_first(engine):
    r = engine.upscale(make_image((256, 192)), scale=2, enhance=True, prompt="a yellow ball", opts=Options(resolution=256))
    assert r.images[0].size == (512, 384) and "a yellow ball" in r.prompt and r.seed >= 0


def test_api_upscale(client):
    files = {"image": ("in.png", png(make_image((320, 240))), "image/png")}
    job = _done(client, client.post("/api/upscale", data={"width": "800", "wait": "true"}, files=files))
    assert Image.open(io.BytesIO(client.get(job["images"][0]).content)).size == (800, 600)
    assert job["params"]["size"] == [800, 600]
    assert client.post("/api/upscale", files=files).status_code == 400  # no size
    assert client.post("/api/upscale", data={"scale": "2", "model": "nope"}, files=files).status_code == 400
    models = client.get("/api/upscale/models").json()
    assert models["default"] == "realesrgan-x4plus" and len(models["models"]) == 4


def test_cli_upscale(tmp_path):
    src = tmp_path / "src.png"
    make_image((100, 80)).save(src)
    out = tmp_path / "big.png"
    assert cli_main(["upscale", "-i", str(src), "-m", "mock", "--scale", "2.5", "--tile", "64", "-o", str(out)]) == 0
    assert Image.open(out).size == (250, 200)


def test_api_documents_generation_settings(client):
    # The web UI's settings help has an API counterpart: every sampling field is described in /docs.
    spec = client.get("/openapi.json").json()
    ref = spec["paths"]["/api/generate"]["post"]["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    fields = spec["components"]["schemas"][ref.rsplit("/", 1)[1]]["properties"]
    for name in ("width", "height", "steps", "seed", "cfg", "negative_prompt", "num_images", "resolution", "variant", "preview"):
        assert fields[name].get("description"), name


def test_auto_size_returns_exact_input_dimensions(engine):
    # Sizes that aren't on the pipeline's 32 px grid must still come back exactly.
    odd = make_image((641, 479))
    assert engine.generate("a fox", [odd], opts=Options(resolution=512)).images[0].size == (641, 479)
    assert engine.combine([make_image(), odd], "both", opts=Options(resolution=512)).images[0].size == (641, 479)
    assert engine.edit(odd, "make it red", opts=Options(resolution=512)).images[0].size == (641, 479)
    mask = sel.mask_from_boxes([[100, 100, 300, 300]], odd.size)
    r = engine.controlnet("a cat", inpaint_image=odd, mask=mask, opts=Options(resolution=512))
    assert r.images[0].size == (641, 479) and r.info["size"] == [641, 479]
    r = engine.controlnet("a cat", control_map=make_image((333, 517)), opts=Options(resolution=512))
    assert r.images[0].size == (333, 517) and r.extras["control"].size == (333, 517)


# ---------------------------------------------------------------- compose


def test_cutout_crops_selection_onto_white():
    img = make_image()
    mask = sel.mask_from_boxes([[200, 150, 400, 350]], img.size)
    out = sel.cutout(img, mask, pad=0)
    assert out.mode == "RGB" and out.size == (201, 201)  # PIL boxes are inclusive
    assert sel.cutout(img, None).size == img.size


def test_compose_prompt_names_every_component(engine):
    from qwen_image.engine import Component

    mask = sel.mask_from_boxes([[200, 150, 400, 350]], (640, 480))
    parts = [Component(make_image(), mask, "the yellow ball"), Component(make_image(color=(0, 0, 0)), None, "")]
    r = engine.compose(parts, "on a table", opts=Options(resolution=512))
    assert r.info["components"] == 2
    assert "image 1 is the yellow ball" in r.prompt and "image 2 is a component" in r.prompt and "on a table" in r.prompt
    assert r.images[0].size == (576, 448)  # follows the source image's shape, not the small cutout's
    with pytest.raises(ValueError):
        engine.compose([])
    with pytest.raises(ValueError):
        engine.compose(parts * 6)


def test_api_compose_with_selection_and_mask(client):
    img = make_image()
    mask = sel.mask_from_boxes([[180, 130, 420, 370]], img.size)
    files = [
        ("images", ("a.png", png(img), "image/png")),
        ("images", ("b.png", png(img), "image/png")),
        ("masks", ("m.png", png(mask), "image/png")),
    ]
    components = [
        {"image": 0, "mask": 0, "label": "the ball"},
        {"image": 1, "selection": {"boxes": [[0, 0, 100, 100]]}},
        {"image": 1},
    ]
    data = {"components": json.dumps(components), "prompt": "a scene", "variant": "mock", "wait": "true"}
    job = _done(client, client.post("/api/compose", data=data, files=files))
    assert job["params"]["components"] == 3 and "image 1 is the ball" in job["prompt"]


@pytest.mark.parametrize("components", ["not json", "[]", '[{"image": 5}]', '[{"image": 0, "mask": 0}]'])
def test_api_compose_rejects_bad_components(client, components):
    files = [("images", ("a.png", png(make_image()), "image/png"))]
    r = client.post("/api/compose", data={"components": components, "variant": "mock"}, files=files)
    assert r.status_code == 400


def test_cli_compose(tmp_path):
    src = tmp_path / "src.png"
    make_image().save(src)
    out = tmp_path / "c.png"
    args = ["compose", "-c", f"{src}|box=180,130,420,370|label=the ball", "-c", str(src), "-p", "together", "-m", "mock", "-o", str(out)]
    assert cli_main(args) == 0 and out.exists()


# ---------------------------------------------------------------- unloading


def test_unload_drops_every_model(engine):
    assert engine.unload() == {"unloaded": [], "vram": None}
    engine.generate("a fox", opts=Options(resolution=256))
    engine.control_branch = engine.segmenter._model = object()
    engine.annotators._models["depth"] = engine.upscalers._models["realesrgan-x2"] = object()
    assert engine.unload()["unloaded"] == ["mock", "controlnet", "auto-select", "depth", "realesrgan-x2"]
    assert engine.pipe is engine.variant is engine.control_branch is None and not engine.segmenter.loaded
    engine.generate("a fox", opts=Options(resolution=256))  # loads again
    assert engine.unload()["unloaded"] == ["mock"]


def test_switching_variants_keeps_the_other_models(engine):
    engine.load("mock")
    engine.control_branch = object()
    engine._drop_pipeline()
    assert engine.pipe is None and engine.control_branch is not None


def test_api_unload(client):
    client.post("/api/generate", data={"prompt": "a fox", "resolution": 256, "variant": "mock", "wait": "true"})
    client.app.state.engine.segmenter._model = object()
    assert client.get("/api/health").json()["loaded"] == ["mock", "auto-select"]  # a small model takes GPU memory too
    client.app.state.engine.segmenter._model = None
    assert client.post("/api/unload").json() == {"unloaded": ["mock"], "vram": None}
    assert client.get("/api/health").json()["loaded"] == []
    assert client.post("/api/models/unload").json()["unloaded"] == []


def test_api_unload_never_interrupts_a_job(client):
    started, release, waited = threading.Event(), threading.Event(), []

    def run(hooks):
        client.app.state.engine.load("mock")
        started.set()
        assert release.wait(10)
        assert client.app.state.engine.pipe is not None

    job = client.app.state.jobs.submit("generate", {}, run)
    assert started.wait(10)
    r = client.post("/api/unload")
    assert r.status_code == 409 and "in use" in r.json()["detail"]
    waiter = threading.Thread(target=lambda: waited.append(client.post("/api/unload", params={"wait": True}).json()))
    waiter.start()
    waiter.join(0.3)
    assert waiter.is_alive()
    release.set()
    waiter.join(10)
    assert job.status == "done" and waited == [{"unloaded": ["mock"], "vram": None}]


# ---------------------------------------------------------------- where the weights go


@pytest.mark.parametrize(
    "ram, vram, total, mode",
    [
        (14.0, 17.0, 24, "model"),  # room in RAM for what leaves the GPU
        (9.5, 17.0, 24, "none"),  # it would fit, but leave too little for the rest of the computer
        (6.0, 17.0, 24, "none"),  # not in RAM, but the GPU can hold everything
        (6.0, 11.0, 24, "model"),  # in neither
        (None, 17.0, 24, "model"),  # unknown (Windows)
        (6.0, 40.0, 48, "none"),
    ],
)
def test_auto_offload_needs_room_in_ram(monkeypatch, ram, vram, total, mode):
    torch = pytest.importorskip("torch")
    from types import SimpleNamespace

    from qwen_image import models

    gb = 1024**3
    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "get_device_properties", lambda _: SimpleNamespace(total_memory=total * gb))
    monkeypatch.setattr(torch.cuda, "mem_get_info", lambda: (vram * gb, total * gb))
    monkeypatch.setattr(models, "available_ram_gb", lambda: ram)
    monkeypatch.setattr(models, "placed_gb", lambda pipe: (5.0, 4.5))
    assert models.resolve_offload("auto", None) == mode
    assert models.resolve_offload("sequential", None) == "sequential"


def test_a_model_that_the_ram_cannot_hold(tmp_path, monkeypatch):
    from qwen_image import models
    from qwen_image.variants import get_variant

    (tmp_path / "vae").mkdir()
    (tmp_path / "vae" / "model.safetensors").write_bytes(bytes(1024**2))
    monkeypatch.setattr(models, "available_ram_gb", lambda: 0.0005)
    with pytest.raises(RuntimeError, match="out of memory"):
        models.check_ram(get_variant("bf16"), str(tmp_path), "auto")
    models.check_ram(get_variant("bf16"), str(tmp_path), "model")  # asked for
    models.check_ram(get_variant("gguf-q4_k_m"), str(tmp_path), "auto")
    monkeypatch.setattr(models, "available_ram_gb", lambda: None)
    models.check_ram(get_variant("bf16"), str(tmp_path), "auto")


def test_memory_readings(tmp_path):
    torch = pytest.importorskip("torch")
    from types import SimpleNamespace

    from qwen_image import models

    info = tmp_path / "meminfo"
    info.write_text("MemTotal:       32768000 kB\nMemFree:          100 kB\nMemAvailable:    6291456 kB\n")
    assert models.available_ram_gb(str(info)) == 6 and models.available_ram_gb(str(tmp_path / "none")) is None
    pipe = SimpleNamespace(components={"vae": torch.nn.Linear(1024, 1024, bias=False), "tokenizer": object(), "none": None})
    assert models.placed_gb(pipe) == (0, 4 / 1024)
    models.free_memory()


# ---------------------------------------------------------------- shapes, memory, and what needs no GPU


@pytest.mark.parametrize("size", [{"width": 512, "height": 1024}, {"width": 512}, {}])
def test_an_edit_inside_a_selection_is_not_squeezed(engine, monkeypatch, size):
    """The result goes back into the picture, so it has to be made in its shape, whatever size was asked for."""
    image, asked = make_image((640, 320)), []
    mask = sel.mask_from_boxes([[100, 50, 500, 300]], image.size)
    run = engine._run

    def watch(prompt, images, opts, hooks, variant, pipe_kwargs=None):
        asked.append(output_dims(opts.width, opts.height, images, opts.resolution))
        return run(prompt, images, opts, hooks, variant)

    monkeypatch.setattr(engine, "_run", watch)
    opts = Options(resolution=512, **size)
    results = [
        engine.edit(image, "make it blue", mask, opts=opts),
        engine.face(image, make_image(), mask, opts=opts),
        engine.controlnet("a fox", inpaint_image=image, mask=mask, opts=opts),
    ]
    assert [r.images[0].size for r in results] == [image.size] * 3
    for width, height in asked:
        assert width / height == pytest.approx(2, rel=0.15)
        assert width * height == pytest.approx((size.get("width") or 512) * (size.get("height") or 512), rel=0.7)
    # Nothing goes back into the picture here, so it is made as asked.
    if len(size) == 2:
        assert engine.edit(image, "make it blue", mask, keep_outside=False, opts=opts).images[0].size == (512, 1024)


def test_a_finished_job_lets_go_of_its_images(tmp_path):
    import gc
    import weakref

    class Big:
        pass

    jobs, kept = JobManager(Engine("mock"), tmp_path), []

    def submit(work):
        big = Big()
        kept.append(weakref.ref(big))
        return jobs.submit("test", {}, lambda hooks, big=big: work(hooks))

    def fail(hooks):
        raise ValueError("no")

    started, release = threading.Event(), threading.Event()
    done = [submit(lambda hooks: hooks.preview(make_image(), 1)), submit(fail)]
    running = submit(lambda hooks: (started.set(), release.wait(10)) and None)
    waiting = submit(lambda hooks: None)
    assert started.wait(10)
    jobs.cancel(waiting.id)
    release.set()
    for job in (*done, running, waiting):
        assert job.done_event.wait(10) and job.preview_png is None
    jobs.submit("test", {}, lambda hooks: None).done_event.wait(10)  # the one before is put away by now
    gc.collect()
    assert [ref() for ref in kept] == [None] * 4 and [j.status for j in (*done, running, waiting)] == ["done", "error", "done", "cancelled"]


def test_what_needs_no_model_has_its_own_address(client):
    image = png(make_image())
    box = json.dumps({"boxes": [[200, 150, 400, 350]]})
    both = [
        client.post(path, files={"image": image}, data={"selection": box, "wait": "true", **more}).json()
        for path, more in (("/api/isolate", {"method": "mask"}), ("/api/isolate/mask", {}))
    ]
    pictures = [client.get(job["images"][0]).content for job in both]
    assert [job["status"] for job in both] == ["done", "done"] and pictures[0] == pictures[1]
    points = json.dumps({"points": [[300, 250]]})
    assert client.post("/api/isolate/mask", files={"image": image}, data={"selection": points}).status_code == 400
    assert client.post("/api/isolate/mask", files={"image": image}, data={"selection": "{"}).status_code == 400
    assert client.post("/api/isolate/mask", files={"image": image}).status_code == 400

    data = {"points": "[[300, 250]]"}
    one = client.post("/api/segment", files={"image": image}, data={**data, "method": "color"})
    two = client.post("/api/segment/color", data={**data, "image_id": one.headers["X-Image-Id"]})
    assert two.status_code == 200 and one.content == two.content
    assert client.app.state.engine.loaded == []


def test_pictures_survive_a_restart(client, tmp_path):
    job = _done(client, client.post("/api/generate", data={"prompt": "a fox", "width": "256", "height": "256", "seed": "3", "variant": "mock", "wait": "true"}))
    (tmp_path / "outputs" / "broken").mkdir()
    (tmp_path / "outputs" / "broken" / "job.json").write_text("[]")
    again = TestClient(create_app(Engine("mock"), tmp_path / "outputs"))
    found = again.get(f"/api/jobs/{job['id']}").json()
    assert found["status"] == "done" and found["seed"] == 3 and found["images"] == job["images"] and found["params"] == job["params"]
    assert again.get(job["images"][0]).status_code == 200
