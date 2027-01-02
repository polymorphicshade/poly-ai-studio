import json
import re

import pytest
from conftest import SERVICES

from gateway.services import is_open, load_services

services = load_services(SERVICES, {"QWEN_CHAT_URL": "http://127.0.0.1:9000/", "CHATTERBOX_URL": " "})


def test_the_manifests():
    assert list(services) == ["qwen-chat", "character", "assistant", "chatterbox", "qwen-tts", "stable-audio", "ace-step", "qwen-image", "stable-diffusion", "pixel-art", "draw", "framepack", "wan", "animation", "face", "talk", "edit", "blender", "code", "reverse", "godot", "notebook", "n8n", "browser"]
    assert [s.group for s in services.values()] == ["Chat", "Chat", "Chat", "Audio", "Audio", "Audio", "Audio", "Image", "Image", "Image", "Image", "Video", "Video", "Video", "Video", "Video", "Video", "3D", "Code", "Code", "Games", "Notebook", "Utilities", "Utilities"]
    assert services["qwen-chat"].url == "http://127.0.0.1:9000" and services["chatterbox"].url == "http://chatterbox:8000"
    assert {s.id: (s.embed.setting, s.embed.url) for s in services.values() if s.embed} == {"stable-diffusion": ("WEBUI", ""), "draw": ("DRAW_WEB", "http://draw-web:8080"), "pixel-art": ("PIXEL_ART_WEB", ""), "n8n": ("N8N_WEB", "http://n8n-server:5678")}
    assert load_services(SERVICES, {"DRAW_EMBED_URL": "http://127.0.0.1:9001/"})["draw"].embed.url == "http://127.0.0.1:9001"


def test_what_models_can_do():
    """The shortcuts ask for something that is there, and take what it takes."""
    found = [(s, t) for s in services.values() for t in s.tools]
    assert {t.name for _, t in found} == {"notebook_search", "notebook_read", "notebook_write", "make_picture"}
    for service, tool in found:
        method, _, path = tool.call.partition(" ")
        doc = service.snapshot()
        operation = next(item[method.lower()] for template, item in doc["paths"].items() if re.fullmatch(re.sub(r"\{\w+\}", r"\\{\\w+\\}", template), path) and method.lower() in item)
        known = {p["name"] for p in operation.get("parameters", [])} | set(re.findall(r"\{(\w+)\}", path)) | {"start"}
        for content in operation.get("requestBody", {}).get("content", {}).values():
            known |= set(doc["components"]["schemas"][content["schema"]["$ref"].rsplit("/", 1)[-1]]["properties"])
        assert set(tool.properties) <= known and set(tool.required) <= set(tool.properties), tool.name


@pytest.mark.parametrize("public, service, internal", [
    ("/api/chatterbox/tts/turbo", "chatterbox", "/api/tts/turbo"),
    ("/api/stable-audio/audio/generate", "stable-audio", "/api/audio/generate"),
    ("/api/ace-step/music/cover", "ace-step", "/api/music/cover"),
    ("/v1/messages", "qwen-chat", "/v1/messages"),
    ("/api/qwen-chat/chats/1", "qwen-chat", "/api/chats/1"),
    ("/api/stable-diffusion/txt2img", "stable-diffusion", "/sdapi/v1/txt2img"),
    ("/api/stable-diffusion/controlnet/detect", "stable-diffusion", "/controlnet/detect"),
    ("/api/stable-diffusion/controlnets", "stable-diffusion", "/sdapi/v1/controlnets"),
])
def test_routes(public, service, internal):
    assert services[service].to_internal(public) == internal and services[service].to_public(internal) == public
    assert [s.id for s in services.values() if s.to_internal(public)] == [service]


@pytest.mark.parametrize("service, method, path, gpu", [
    ("chatterbox", "POST", "/api/tts/turbo", True),
    ("chatterbox", "POST", "/api/prompts", False),
    ("chatterbox", "GET", "/api/info", False),
    ("stable-audio", "POST", "/api/audio/generate", True),
    ("ace-step", "POST", "/api/music/generate", True),
    ("ace-step", "POST", "/api/write", True),
    ("qwen-chat", "POST", "/api/chats/1/stop", False),
    ("qwen-chat", "POST", "/api/chats/1/messages", True),
    ("qwen-chat", "POST", "/v1/messages", True),
    ("qwen-chat", "POST", "/api/tools/web_search", False),
    ("qwen-image", "POST", "/api/controlnet/models/x/download", False),
    ("character", "POST", "/api/chats/x/messages", False),  # it asks the others, which take turns themselves
    ("assistant", "POST", "/api/chats/x/messages", False),
    ("qwen-chat", "POST", "/api/files/x/keep", False),
    ("qwen-image", "POST", "/api/generate", True),
    ("framepack", "POST", "/api/join", False),
    ("framepack", "POST", "/api/upscale", True),
    ("framepack", "POST", "/api/frames/clip_1/video", False),
    ("framepack", "POST", "/api/queue/resume", True),
    ("framepack", "POST", "/api/plot", True),
    ("wan", "POST", "/api/animate", True),
    ("wan", "POST", "/api/motion", True),
    ("wan", "POST", "/api/face", True),
    ("wan", "POST", "/api/face/find", True),
    ("wan", "POST", "/api/motions", False),
    ("wan", "POST", "/api/models/load", True),
    ("wan", "POST", "/api/models/download", False),
    ("animation", "POST", "/api/projects/x/run", False),
    ("face", "POST", "/api/projects/x/run", False),
    ("talk", "POST", "/api/load", True),
    ("talk", "POST", "/api/faces/x/clips", False),  # it gets the voice first, and asks for its own turn after that
    ("talk", "POST", "/api/clips/x/render", True),
    ("talk", "POST", "/api/unload", False),
    ("edit", "POST", "/api/projects/x/changes", True),
    ("edit", "POST", "/api/projects/x/export", False),  # it is made on the processor
    ("edit", "POST", "/api/projects/x/improve", False),
    ("edit", "POST", "/api/projects/x/media", False),
    ("edit", "POST", "/api/unload", False),
    ("draw", "POST", "/api/drawings/x/run", False),
    ("pixel-art", "POST", "/api/tools/01/run", False),  # it asks for a lease itself, when its models are there
    ("pixel-art", "POST", "/prompt", False),
    ("blender", "POST", "/api/projects/x/run", False),
    ("code", "POST", "/api/instances", False),
    ("reverse", "POST", "/api/projects/x/targets", False),
    ("godot", "POST", "/api/games/x/builds", False),
    ("notebook", "POST", "/api/run", False),
    ("n8n", "POST", "/api/workflows/x/run", False),
    ("browser", "POST", "/api/ask", False),
    ("stable-diffusion", "POST", "/sdapi/v1/txt2img", True),
    ("stable-diffusion", "POST", "/sdapi/v1/interrupt", False),
    ("stable-diffusion", "POST", "/run/predict", False),  # the web UI's: it asks for a lease itself
])
def test_what_needs_the_gpu(service, method, path, gpu):
    assert services[service].needs_gpu(method, path) is gpu


@pytest.mark.parametrize("method, path, everyone", [
    ("GET", "/api/godot/play/0123456789abcdefghij_-AB/index.html", True),
    ("HEAD", "/api/godot/play/0123456789abcdefghij_-AB/index.audio.worklet.js", True),
    ("POST", "/api/godot/play/0123456789abcdefghij_-AB/index.html", False),
    ("GET", "/api/godot/play/short/index.html", False),
    ("GET", "/api/godot/play/0123456789abcdefghij_-AB/../../games", False),
    ("GET", "/api/godot/play/0123456789abcdefghij_-AB/..%2f..%2fgames", False),
    ("GET", "/api/godot/play/0123456789abcdefghij_-AB/..", False),
    ("GET", "/api/godot/games", False),
    ("GET", "/api/code/instances", False),
])
def test_what_everyone_can_use(method, path, everyone):
    assert is_open(services, method, path) is everyone


def test_every_light_path_exists():
    """A renamed endpoint would silently start to unload the other services."""
    import re

    for s in services.values():
        if doc := s.snapshot():
            posts = [s.openapi.get("prefix", "") + re.sub(r"\{\w+\}", "x", p) for p, item in doc["paths"].items() if "post" in item]
            assert [p for p in posts if not s.needs_gpu("POST", p)], s.id
            assert s.uses_gpu == any(s.needs_gpu("POST", p) for p in posts)
            assert "/api/unload" in posts and not s.needs_gpu("POST", "/api/unload")


def test_bad_manifests(tmp_path):
    with pytest.raises(ValueError, match="No service.json"):
        load_services(tmp_path, {})
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "service.json").write_text(json.dumps({"id": "x", "colour": "red"}))
    with pytest.raises(ValueError, match="colour"):
        load_services(tmp_path, {})
    (tmp_path / "x" / "service.json").write_text(json.dumps({"id": "x", "url": "http://x", "embed": {"port": 1}}))
    with pytest.raises(ValueError, match="embed"):
        load_services(tmp_path, {})
