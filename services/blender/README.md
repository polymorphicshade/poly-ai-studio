# Blender

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/blender/…`, and `http://<host>:8080/docs` documents them all.

Builds 3D scenes from descriptions. A language model writes Python for [Blender](https://www.blender.org), looks at pictures of the result and corrects it, until it is done. Every request that changes the scene makes a version, and you can go back to any of them. You can also open the scene in Blender itself, in the browser, and work on it together with the model.

1. **Describe the scene**, a room, or a model for a game. Up to four pictures can show what you have in mind, and a PDF, a list or notes can say more about it. Or attach a model you have, such as a `.blend` or an `.obj`, and say what to change about it.
2. **Watch it being built.** Each step shows its code and what the model saw. Work goes on when you close the page. If you stop it, what is there becomes a version.
3. **Change it** with more requests, by hand in Blender, or put files of your own into the scene.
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

There are two ways to bring them: attach up to four to a request, with the paper clip or by dropping them on it, and the model knows that it is about them. Or use **Add a file** under **Versions**, without a request. Either way, the scene with the files as they came is a version of its own, so you can always go back to it. All files of a request together can have 500 MB.

## Blender in the browser

**Open in Blender** starts the real Blender on this machine, with the whole interface, and shows it next to the chat. It is drawn on the GPU and sent as video; mouse and keyboard go back.

- **The model works in the same scene.** You see each step as it happens, and Ctrl+Z takes it back. It knows what you have selected and can look at what you see, so "make this one bigger" works. You can go on working meanwhile. Only while you are in the middle of moving something, it waits for you to finish, and after ten seconds tries something else.
- **What you do becomes a version** when you press **Save version**, or Ctrl+S in Blender, and by itself before the model begins, before you open another project, and when Blender closes. The history says which objects are different, and so does the model's next request.
- **Going back** to an earlier version, or replacing the scene with a file, shows in Blender, too.
- **One project at a time** is open in it. Requests to the others are done as usual, without a window.
- **Close Blender** gives its GPU memory back, about 1 GB, more for large scenes. It closes by itself when nobody has looked at it for `BLENDER_IDLE_MINUTES`, unless it renders something.
- **Settings and add-ons** stay, in `CONFIG_DIR/blender-desktop/blender`. Blender has no internet, so it can't download extensions: put them into that folder's `scripts/addons` or `extensions/user_default`. Files that you save anywhere but as the scene are lost when the container is replaced. Get your scene, and exports of it, with **Download**.
- Copy and paste work inside Blender, but not between it and your computer. There is no sound.

### What the computer needs

- **https.** Browsers only show this kind of video on a page that came over https, or from `localhost`. Open `https://<host>:8443`; the tab has a link. The browser warns about the certificate the first time, because this machine made it.
- **The GPU, with the right to draw on it.** That takes the NVIDIA Container Toolkit 1.20.1 or newer, and on the host a device called `/dev/nvidia-modeset`. If it isn't there: `sudo nvidia-modprobe --modeset`. With a driver older than 595.80, it also takes the kernel options `nvidia-drm.modeset=1 nvidia-drm.fbdev=1`.
- A browser with WebCodecs: Chrome, Edge, Firefox or Safari as they are today.

If the picture is slow, Blender probably draws on the processor. These say what it uses, and why:

```bash
docker compose logs blender-desktop
docker compose exec blender-desktop selkies gpu-probe
```

If it stays black, try `BLENDER_WAYLAND=false`. Without this container (`docker compose rm -sf blender-desktop`), everything else goes on working.

## Models

The button under the project's name chooses who does the work.

- **Qwen Chat** is on this machine, free and private. It uses the model of the Chat tab, or any other you choose: one that is on the disk, or one from Hugging Face by its name. It has to be able to use tools; turn off "It can see pictures" if it only knows text. Ask for one thing at a time, and start simple. `CHAT_CONTEXT` limits how much it can do in one request; when it is full, what was built is kept, and "go on" continues.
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

## Three containers

What a model writes is run as it is, so it runs where it can do no harm: `blender-worker` has Blender without a window, but no network, none of your folders, and no keys. It gets scenes and gives them back over a socket. Each request has a Blender of its own that ends with it. Code that takes longer than `BLENDER_TIMEOUT` is stopped, and a crash costs only the last step.

`blender-desktop` has the Blender that you see. It has no network either, and one folder: the open scene until it is a version, and Blender's settings. If code hangs, or Blender crashes, it starts again with the scene as it was before that step. It draws with the GPU, so it comes closer to the machine than the other one: the graphics driver. Its picture comes from [Selkies](https://github.com/selkies-project/selkies), whose way to your clipboard, files, microphone and camera is off. The page that shows it comes from the service's own container, and may load nothing from elsewhere.

Previews, exports and the pictures for the model are made in `blender-worker`, on the processor, from a copy of the scene. So they never wait for the GPU, and don't disturb what you see. `BLENDER_MEMORY` limits the memory of each of the two.

If you download a `.blend` and Blender asks whether to run its scripts, there is no reason to allow that.

## API

```bash
S=http://localhost:8080/api/blender

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Island", "settings": {"provider": "local"}}'
curl $S/projects/island/run -F prompt="A small island with three palm trees" -F images=@sketch.png
curl $S/projects/island/run -F prompt="Give the boat a red sail" -F files=@boat.obj
curl $S/projects/island                                          # until run.state is idle; then versions has the new one first
curl -OJ $S/projects/island/versions/latest/files/glb
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The formats, and in `problem` why Blender can't be used, if so |
| GET / POST | `/api/projects` | All projects · a new one: `name`, `settings` (`provider`, `model`, `effort`, `sees`, `steps`) |
| GET / PATCH / DELETE | `/api/projects/{id}` | Everything about one · change `name` or some `settings` · delete it with all versions |
| POST | `…/run` | Ask for something: `prompt`, `images`, `documents` to go by, and `files` to put into the scene first |
| POST | `…/stop` | Stop. What was built becomes a version |
| POST | `…/files` | Put a `file` into the scene |
| POST | `…/versions/{version}/restore` | Go back to a version. It becomes a new one, so nothing is lost |
| POST | `…/desktop` | Open it in the Blender that you can see. Changes of the one that was open become a version |
| POST | `…/save` | Make a version of what was changed there by hand |
| GET / DELETE | `/api/desktop` | What is open there, whether it has `changed`, and in `problem` why it can't be used · close it |
| GET | `/api/desktop/view/` | The page that shows it |
| GET | `…/versions/{version}/files/{format}` | Download it: `blend`, `fbx`, `glb`, `obj`, `stl` or `usdz` |
| GET | `…/versions/{version}/preview` · `…/code` | Its picture · the code that made it |

`{version}` is the commit, or `latest`.

## Development

```bash
uv run pytest                 # with stand-ins for Blender and the models

# The real Blender, on Linux, Windows or a Mac:
uv venv --python 3.13 ~/bpy && uv pip install --python ~/bpy bpy==5.3.1
BLENDER_PYTHON=~/bpy/bin/python uv run pytest
BLENDER_APP=~/blender-5.3.1-linux-x64/blender xvfb-run uv run pytest tests/test_live.py    # the one with a window; opens one

~/bpy/bin/python worker/server.py --listen tcp://127.0.0.1:8107
BLENDER_WORKER_URL=tcp://127.0.0.1:8107 GATEWAY_URL=http://127.0.0.1:8090 uv run blender-studio serve --port 8106
```

`python worker/desktop.py --listen tcp://127.0.0.1:8108 --scenes /tmp/scenes -- ~/blender-5.3.1-linux-x64/blender` is the visible Blender, for `BLENDER_DESKTOP_URL=tcp://127.0.0.1:8108`: the model then works in that window. For the picture in the browser, `BLENDER_STREAM_URL` is the address of Selkies' WebSocket, and `BLENDER_VIEWER_DIR` the folder of its web page.

Layout: `src/blender_studio/` contains `agent.py` (the model at work: its instructions and tools), `runs.py` (requests, versions, files), `worker.py` (the way to Blender), `desktop.py` (the Blender that people see), `history.py` (Git), `store.py` (projects) and `app.py` (FastAPI). `worker/` has the other two containers. In `blender-worker`, `server.py` starts a Blender for each connection, and `session.py` is what runs in it. In `blender-desktop`, `desktop.py` starts the one with a window and `live.py` runs in it; `desktop/` has what starts them and the settings of the window manager.

Both Dockerfiles in `worker/` need the same version of Blender, and `worker/desktop.Dockerfile` and `Dockerfile` the same version of Selkies. With a new version of Blender, check what `agent.py` tells the models about it: `tests/test_worker.py` tests that against the real one.
