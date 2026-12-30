"""Stand-ins for SpriteKiln's folder, for ComfyUI, for Wan and for the models that chat."""

import asyncio
import io
import json
import time
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient
from model import FakeModel
from PIL import Image

from pixel_art.app import create_app
from pixel_art.comfy import ComfyError
from pixel_art.config import Settings

SAVE = {"images": ["4", 0], "filename_prefix": "spritekiln/hero", "upscale": 8, "as_animation": False, "fps": 8.0}
WORKFLOWS = {
    "01_text": {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "tiny.safetensors"}},
        "3": {"class_type": "SK_StylePreset", "inputs": {"subject": "a hero", "style": "character", "art_width": 32}},
        "4": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "positive": ["3", 0], "seed": 7}},
        "5": {"class_type": "SK_SavePixelArt", "inputs": SAVE},
    },
    "15_sheet": {
        "2": {"class_type": "LoadImage", "inputs": {"image": "spritekiln_example_sheet.png"}, "_meta": {"title": "Sheet"}},
        "3": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["2", 0], "alpha": ["2", 1]}},
        "4": {"class_type": "SK_SliceSheet", "inputs": {"sheet": ["3", 0], "rows": 4, "columns": 4}},
        "5": {"class_type": "SK_SavePixelArt", "inputs": SAVE | {"as_animation": True}},
    },
    "18b_gear": {
        "1": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "gear.safetensors"}},
        "4": {"class_type": "KSampler", "inputs": {"model": ["1", 0], "seed": 1}},
        "5": {"class_type": "SK_SavePixelArt", "inputs": SAVE},
    },
}
INFO = {
    "SK_StylePreset": {"input": {"required": {"subject": ["STRING", {"multiline": True}], "style": [["character", "item sheet"]], "art_width": ["INT", {"default": 32, "min": 0, "max": 512}]}}},
    "SK_SliceSheet": {"input": {"required": {"rows": ["INT", {"min": 1, "max": 64}], "columns": ["INT", {"min": 1, "max": 64}]}}},
    "LoadImage": {"input": {"required": {"image": [["a.png"]]}}},
    "UNETLoader": {"input": {"required": {"unet_name": [[]]}}},
}
MODELS = [
    {"name": "tiny.safetensors", "directory": "diffusion_models", "url": "https://models.lan/tiny.safetensors"},
    {"name": "gear.safetensors", "directory": "loras", "url": "", "page": "https://civitai.lan/gear"},
]
APP_JS = 'const TOOLS = {\n  "01": ["Text to sprite", "Describe a character."],\n  "15": ["Sheet to GIF", "Slice a sheet."],\n};\n\nboot();\n'


def picture(size=(32, 32), colour=(200, 30, 30, 255)):
    """A square with empty space around it."""
    out = Image.new("RGBA", size)
    out.paste(colour, (size[0] // 4, size[1] // 4, 3 * size[0] // 4, 3 * size[1] // 4))
    return out


def png(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def save_animation(folder, name="hero_00001", frames=4, columns=2, side=16):
    """As SpriteKiln saves one."""
    folder.mkdir(parents=True, exist_ok=True)
    sheet = Image.new("RGBA", (columns * side, (frames + columns - 1) // columns * side))
    places = []
    for i in range(frames):
        x, y = i % columns * side, i // columns * side
        sheet.paste(picture((side, side), (60 * i, 0, 0, 255)), (x, y))
        places.append({"filename": f"{i}", "frame": {"x": x, "y": y, "w": side, "h": side}, "duration": 125})
    sheet.save(folder / f"{name}_sheet.png")
    (folder / f"{name}_sheet.json").write_text(json.dumps({"frames": places, "meta": {"frameTags": [{"name": "walk"}]}}))
    sheet.save(folder / f"{name}.gif")


class FakeComfy:
    """Saves a sprite, or an animation, for each run. ``hold``: until it is set, a run goes on."""

    def __init__(self, config):
        self.config, self.graphs, self.error, self.hold = config, [], None, None
        self.is_running = self.is_busy = False

    async def work(self, run_id, graph, say, tell, keep):
        self.graphs.append(graph)
        self.is_running = self.is_busy = True
        try:
            say("")
            tell({"type": "execution_start", "data": {"prompt_id": run_id}})
            if self.hold:
                await self.hold.wait()
            if self.error:
                raise ComfyError(self.error)
            number, saver = next((n, node) for n, node in graph.items() if node["class_type"] == "SK_SavePixelArt")
            folder, name = self.config.outputs_dir / "spritekiln", f"hero_{len(self.graphs):05}"
            folder.mkdir(parents=True, exist_ok=True)
            if saver["inputs"]["as_animation"]:
                save_animation(folder, name)
                made = f"{name}.gif"
            else:
                picture().save(folder / f"{name}.png")
                picture((256, 256)).save(folder / f"{name}_x8.png")
                made = f"{name}_x8.png"
            about = {"prompt_id": run_id, "node": number, "output": {"images": [{"filename": made, "subfolder": "spritekiln", "type": "output"}]}}
            keep(about, self.config.data_dir)
            tell({"type": "executed", "data": about})
            return {"end": "execution_success", "about": {}, "skipped": ""}
        finally:
            self.is_busy = False

    async def unload(self):
        there, self.is_running = self.is_running, False
        return there

    def kill(self):
        self.is_running = False

    async def close(self):
        pass


class FakeWan:
    """Answers as the gateway does for the Wan service."""

    def __init__(self):
        self.asked, self.running, self.k = [], True, 14

    def __call__(self, request):
        path = request.url.path
        if not self.running:
            return httpx.Response(503, json={"detail": "Wan is not running"})
        self.asked.append((request.method, path, request.content))
        if path.endswith("/image-to-video"):
            return httpx.Response(202, json={"id": "job"})
        if path.endswith("/videos/0"):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as files:
                for i in range(5):
                    frame = Image.new("RGBA", (640, 640))
                    frame.paste(picture().crop((8, 8, 24, 24)).resize((448, 448), Image.Resampling.NEAREST), (96, 96))
                    files.writestr(f"{i:04}.png", png(frame))
            return httpx.Response(200, content=out.getvalue())
        return httpx.Response(200, json={"status": "done"})


class World:
    def __init__(self, client, config, comfy, wan, model):
        self.client, self.config, self.comfy, self.wan, self.model = client, config, comfy, wan, model

    def run(self, tool, files=(), **form):
        """Returns the run when it is over."""
        r = self.client.post(f"/api/tools/{tool}/run", data={"settings": json.dumps(form.pop("settings", {})), **form}, files=[("pictures", f) for f in files])
        assert r.status_code == 202, r.text
        return self.until(f"/api/runs/{r.json()['id']}", lambda run: run["status"] not in ("queued", "running"))

    def ask(self, prompt, *answers, files=(), **settings):
        """A model's work in a new project. Returns the project."""
        self.model.answers += answers
        project = self.client.post("/api/projects", json={"name": "Game", "settings": settings}).json()["id"]
        r = self.client.post(f"/api/projects/{project}/run", data={"prompt": prompt}, files=[("files", f) for f in files])
        assert r.status_code == 202, r.text
        return self.until(f"/api/projects/{project}", lambda p: p["run"]["state"] == "idle")

    def until(self, path, over):
        for _ in range(1000):
            got = self.client.get(path).json()
            if over(got):
                return got
            time.sleep(0.01)
        raise AssertionError(f"It isn't over: {got}")

    def results(self):
        """What the tools told the model, one text for each call."""
        out = []
        for message in self.model.requests[-1].body["messages"][1:]:
            for block in message["content"]:
                if block["type"] == "tool_result":
                    content = block["content"]
                    out.append(content if isinstance(content, str) else "\n".join(b.get("text", "[picture]") for b in content))
        return out


def make_kiln(folder):
    kiln = folder / "custom_nodes" / "spritekiln"
    for name in ("webui/art", "workflows/api", "scripts", "ComfyUI-SpriteKiln", "example_inputs"):
        (kiln / name).mkdir(parents=True)
    for name, graph in WORKFLOWS.items():
        (kiln / "workflows" / "api" / f"{name}.api.json").write_text(json.dumps(graph))
    index = [{"file": f"SpriteKiln_{name}.json", "title": name, "description": ""} for name in WORKFLOWS]
    (kiln / "workflows" / "api" / "index.json").write_text(json.dumps(index))
    (kiln / "webui" / "app.js").write_text(APP_JS)
    (kiln / "webui" / "index.html").write_text('<html><head></head><body><script src="viewer.js"></script>\n<script src="app.js"></script></body></html>')
    for name in ("style.css", "viewer.js"):
        (kiln / "webui" / name).write_text("")
    (kiln / "ComfyUI-SpriteKiln" / "style_loras.py").write_text("def style_lora(style, model):\n    return None\n")
    (kiln / "scripts" / "models.json").write_text(json.dumps(MODELS))
    for name in ("sprite", "sheet"):
        picture().save(kiln / "example_inputs" / f"spritekiln_example_{name}.png")
    (folder / "node_info.json").write_text(json.dumps(INFO))


@pytest.fixture()
def world(tmp_path):
    make_kiln(tmp_path / "comfyui")
    config = Settings(comfyui_dir=tmp_path / "comfyui", web_dir=tmp_path / "web", models_dir=tmp_path / "models", outputs_dir=tmp_path / "outputs", data_dir=tmp_path / "data", offline=True)
    model = config.models_dir / "diffusion_models" / "tiny.safetensors"
    model.parent.mkdir(parents=True)
    model.write_bytes(b"weights")
    config.web_dir.mkdir()
    for name in ("studio.js", "studio.css"):
        (config.web_dir / name).write_text("// added")
    comfy, wan, chat = FakeComfy(config), FakeWan(), FakeModel()
    app = create_app(config, chat.client(), httpx.AsyncClient(transport=httpx.MockTransport(wan)), comfy)
    with TestClient(app) as client:
        yield World(client, config, comfy, wan, chat)


@pytest.fixture()
def held(world):
    """ComfyUI goes on until the test sets this, or stops the run."""
    world.comfy.hold = asyncio.Event()
    return world.comfy.hold
