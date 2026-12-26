# Blender

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/blender/…`, and `http://<host>:8080/docs` documents them all.

Builds 3D scenes from descriptions. A language model writes Python for [Blender](https://www.blender.org), looks at pictures of the result and corrects it, until it is done. Every request that changes the scene makes a version, and you can go back to any of them.

1. **Describe the scene**, a room, or a model for a game. Up to four pictures can show what you have in mind.
2. **Watch it being built.** Each step shows its code and what the model saw. Work goes on when you close the page. If you stop it, what is there becomes a version.
3. **Change it** with more requests, or put files of your own into the scene.
4. **Download it.**

| Format | For |
|---|---|
| `.blend` | Blender. Pictures are packed into it |
| `.fbx` | Unity: metres, Y up, textures inside |
| `.glb` | Godot, Unreal Engine, web pages |
| `.obj` in a ZIP | Most other programs |
| `.stl` | 3D printers, in millimetres |
| `.usdz` | Apple devices and film tools |

Game engines only take plain colours and image textures over. Blender's procedural textures get lost in every format but its own: ask for the materials to be **baked** to images first.

`.blend`, `.glb`, `.fbx`, `.obj` (without its material file), `.stl`, `.ply` and `.usdz` can be read. A `.blend` takes the place of the scene, the others are added to it.

## Models

The button under the project's name chooses who does the work.

- **Qwen Chat** is on this machine, free and private. Ask for one thing at a time, and start simple. `CHAT_CONTEXT` limits how much it can do in one request; when it is full, what was built is kept, and "go on" continues.
- **Anthropic** and **OpenRouter** use your key from AI Studio's settings, and bill you. The requests, the code and the pictures of the scene are sent there. With Anthropic, the usual model is Claude Opus 5.6, which needs an account in which data is kept for 30 days. If its safety checks decline a harmless request, Anthropic answers it with another of its models.

Models work much better if they can see. For one that only knows text, turn **It can see pictures** off.

## Versions are Git commits

Each project is an ordinary Git repository, `CONFIG_DIR/blender/<project>`, with a commit for each version:

| File | |
|---|---|
| `scene.blend` | The scene |
| `preview.png` | A picture of it |
| `scene.json` | Its objects with their places and sizes, so that `git diff` can show what has changed |
| `changes.py` | The code that made this version from the one before |

Your request is the title of the commit, and the model's answer its text. You can use any Git program on the folder, and push it somewhere: `git remote add origin …`, `git push -u origin main`. The folder belongs to user 1000. Scenes are stored whole with every version, so projects with large textures grow; Git LFS isn't set up.

The chat isn't in the repository. It is in `CONFIG_DIR/blender/.studio/<project>`.

## Two containers

What a model writes is run as it is, so it runs where it can do no harm: `blender-worker` has Blender, but no network, none of your folders, and no keys. It gets scenes and gives them back over a socket. Each request has a Blender of its own that ends with it. Code that takes longer than `BLENDER_TIMEOUT` is stopped, and a crash costs only the last step.

Pictures are rendered on the processor, so they need no GPU and never wait for one. `BLENDER_MEMORY` limits the memory of the worker.

If you download a `.blend` and Blender asks whether to run its scripts, there is no reason to allow that.

## API

```bash
S=http://localhost:8080/api/blender

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Island", "settings": {"provider": "local"}}'
curl $S/projects/island/run -F prompt="A small island with three palm trees" -F images=@sketch.png
curl $S/projects/island                                          # until run.state is idle; then versions has the new one first
curl -OJ $S/projects/island/versions/latest/files/glb
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The formats, and in `problem` why Blender can't be used, if so |
| GET / POST | `/api/projects` | All projects · a new one: `name`, `settings` (`provider`, `model`, `effort`, `sees`, `steps`) |
| GET / PATCH / DELETE | `/api/projects/{id}` | Everything about one · change `name` or some `settings` · delete it with all versions |
| POST | `…/run` | Ask for something: `prompt`, `images` |
| POST | `…/stop` | Stop. What was built becomes a version |
| POST | `…/files` | Put a `file` into the scene |
| POST | `…/versions/{version}/restore` | Go back to a version. It becomes a new one, so nothing is lost |
| GET | `…/versions/{version}/files/{format}` | Download it: `blend`, `fbx`, `glb`, `obj`, `stl` or `usdz` |
| GET | `…/versions/{version}/preview` · `…/code` | Its picture · the code that made it |

`{version}` is the commit, or `latest`.

## Development

```bash
uv run pytest                 # with stand-ins for Blender and the models

# The real Blender, on Linux, Windows or a Mac:
uv venv --python 3.13 ~/bpy && uv pip install --python ~/bpy bpy==5.3.1
BLENDER_PYTHON=~/bpy/bin/python uv run pytest

~/bpy/bin/python worker/server.py --listen tcp://127.0.0.1:8107
BLENDER_WORKER_URL=tcp://127.0.0.1:8107 GATEWAY_URL=http://127.0.0.1:8090 uv run blender-studio serve --port 8106
```

Layout: `src/blender_studio/` contains `agent.py` (the model at work: its instructions and tools), `runs.py` (requests, versions, files), `worker.py` (the way to Blender), `history.py` (Git), `store.py` (projects) and `app.py` (FastAPI). `worker/` is the other container: `server.py` starts a Blender for each connection, and `session.py` is what runs in it.

With a new version of Blender, check what `agent.py` tells the models about it: `tests/test_worker.py` tests that against the real one.
