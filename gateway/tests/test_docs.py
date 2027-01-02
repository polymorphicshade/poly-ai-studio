import json


def refs(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "$ref" and isinstance(v, str):
                yield v
            else:
                yield from refs(v)
    elif isinstance(node, list):
        for v in node:
            yield from refs(v)


def test_one_document_for_everything(world, client):
    world.stop("qwen-chat", "character", "assistant", "chatterbox", "qwen-tts", "stable-audio", "ace-step", "qwen-image", "stable-diffusion", "pixel-art", "draw", "framepack", "wan", "animation", "face", "talk", "edit", "blender", "code", "reverse", "godot", "notebook", "n8n", "browser")
    doc = client.get("/openapi.json").json()
    paths = doc["paths"]
    for path in ("/api/status", "/api/chatterbox/tts/turbo", "/api/qwen-tts/tts/design", "/api/qwen-image/generate",
                 "/api/stable-audio/audio/inpaint", "/api/ace-step/music/generate", "/api/ace-step/write",
                 "/api/framepack/generate", "/api/framepack/presets/{generation_type}/{name}", "/api/qwen-chat/chats",
                 "/api/character/chats/{chat_id}/messages", "/api/assistant/assistants/{assistant_id}/messages", "/api/wan/animate", "/api/animation/projects/{project_id}/run",
                 "/api/face/projects/{project_id}/run", "/api/talk/faces/{face_id}/clips", "/api/edit/projects/{project_id}/changes", "/api/blender/projects/{project_id}/run", "/api/code/instances/{instance_id}/input", "/api/reverse/projects/{project_id}/findings", "/api/godot/games/{game_id}/builds",
                 "/api/draw/drawings/{drawing_id}/run", "/api/pixel-art/tools/{tool}/run", "/api/notebook/pages/{name}", "/api/n8n/workflows/{workflow_id}/ask", "/api/n8n/mcp", "/api/browser/tools/{name}", "/api/browser/mcp", "/v1/messages"):
        assert path in paths, path
    assert not [p for p in paths if not p.startswith(("/api/", "/v1/"))]
    assert paths["/api/chatterbox/tts/turbo"]["post"]["tags"] == ["Chatterbox"]
    for ref in refs(doc):
        node = doc
        for key in ref.removeprefix("#/").split("/"):
            node = node[key]
    ids = [op["operationId"] for item in paths.values() for op in item.values() if isinstance(op, dict) and "operationId" in op]
    assert len(ids) == len(set(ids))
    tags = {t["name"]: t["description"] for t in doc["tags"]}
    assert "saved copy" in tags["Chatterbox"] and "start it" in tags["Stable Diffusion"]
    assert "poly" not in json.dumps(doc).lower().replace("polygon", "")


def test_a_running_service_describes_itself(client):
    doc = client.get("/openapi.json").json()
    assert "/api/qwen-tts/tts/turbo" in doc["paths"] and "/api/stable-diffusion/txt2img" in doc["paths"]
    assert client.get("/openapi.json").json() == doc  # merging changes nothing for the next time


def test_the_docs_page_works_offline(client):
    page = client.get("/docs").text
    assert "/swagger/swagger-ui-bundle.js" in page and "http://" not in page and "https://" not in page
