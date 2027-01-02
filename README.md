# AI Studio

One web UI and one REST API for text, audio, image and video models on your own NVIDIA GPU, and for pixel art, drawings, 3D scenes, coding agents, reverse engineering, games, notes and workflows that use them.

| Tab | Tool | What it does |
|---|---|---|
| Chat | [Qwen Chat](services/qwen-chat/README.md) | Chat about text, images, video and documents, with web search. OpenAI- and Anthropic-compatible APIs |
| Chat | [Character](services/character/README.md) | Characters of your own to chat with: personality, temperament, memory, and a voice that changes with their mood |
| Chat | [Assistant](services/assistant/README.md) | Helps like Qwen Chat, with a personality, a memory and a voice of its own, and an API to build apps on |
| Audio | [Chatterbox](services/chatterbox/README.md) | Text to speech, voice cloning and conversion, translation, transcription, audio clean-up |
| Audio | [Qwen TTS](services/qwen-tts/README.md) | Voices from a description, emotion control, cloning across languages |
| Audio | [Stable Audio 3](services/stable-audio-3/README.md) | Sound effects and music from a description or a recording, replacing parts, extending |
| Audio | [ACE Step](services/ace-step/README.md) | Songs with vocals and instrumental music, covers, repainting, extending, single tracks |
| Image | [Qwen Image](services/qwen-image/README.md) | Generation, editing, ControlNet, combining images, cutouts, upscaling |
| Image | [Stable Diffusion](services/stable-diffusion-webui/README.md) | The Stable Diffusion WebUI, with ControlNet and other extensions |
| Image | [Pixel Art](services/pixel-art/README.md) | Sprites, animations and tiles for games with SpriteKiln, made by you and by a model that uses the same tools |
| Image | [Draw](services/draw/README.md) | Diagrams, wireframes and sketches in ExcaliDash, drawn by you and by a model in the same drawing |
| Video | [Framepack](services/framepack-studio/README.md) | Image to video, keyframe sequences, long videos that wander between poses at random, extending, comparing settings side by side, and post-processing videos |
| Video | [Wan](services/wan/README.md) | A picture of a character moves like the person in a video, or takes that person's place |
| Video | [Animation](services/animation/README.md) | The same in steps you can look at and correct: key poses from a video, drawn by Qwen Image and joined by Framepack |
| Video | [Face](services/face/README.md) | Gives someone in a finished video the face of a picture, or keeps a face the same in every frame |
| Video | [Talk](services/talk/README.md) | The face in a picture or a video says your text, with a voice or without one. For videos, and as the face of an assistant in your own apps |
| Video | [Edit](services/edit/README.md) | A simple video editor, in which any clip can be changed with words: "Make it snow", "Replace the car with a horse" |
| 3D | [Blender](services/blender/README.md) | 3D scenes and models, built by a model and by you in the same Blender, in the browser, with every version in Git, for Blender, Unity, Godot and others |
| Code | [Code](services/code/README.md) | Claude Code and OpenCode in containers of their own, used in the browser |
| Code | [Reverse Engineer](services/reverse/README.md) | Find out what a program does: an agent reads it with REA and Ghidra, and writes down what it finds and where |
| Games | [Godot](services/godot/README.md) | Games that a coding agent writes, with 3D models from Blender, pixel art, and every version in Git. Play and share them in the browser, or export them for Windows, Linux and macOS |
| Notebook | [Notebook](services/notebook/README.md) | Pages in Markdown that link to each other, which a model writes, sorts and formats when you ask, with every version in Git. Dictate them, and keep those with passwords from AI |
| Utilities | [n8n](services/n8n/README.md) | Workflows that do things by themselves in n8n, built by you, by a model, or by other programs over REST and MCP, with a node for everything AI Studio can do |
| Utilities | [Browser](services/browser/README.md) | A Chromium browser with uBlock Origin and your own add-ons, such as Bitwarden, in which a model does what you ask for. Its downloads are in AI Studio |

The tools share the GPU by themselves. When a request needs another tool's model, it waits until the running work is done, the other tools' models are unloaded, and then it starts. **Unload models** at the top right frees the GPU for other programs. **Restart** next to it restarts all containers of AI Studio, if something hangs: what is running stops, and jobs that wait go on afterwards.

Work goes on when you close the page, and is there when you come back. The jobs button at the top right shows what waits, runs and was made, whichever tool, browser or program started it, and cancels it.

The file button lists everything the tools have made, to look at, download and delete. Under **Models**, it shows what each model takes on the disk, deletes those you don't need, and adds your own: LoRAs, chat models (GGUF), and checkpoints and more for Stable Diffusion. A tool that needs a deleted model again downloads it again, except your own. The settings button has a password for the web UI and the API, and **Auto Unload Models**: turn it off to leave models loaded when you go back and forth between tools whose models fit on the GPU together. **Largest attachment in a chat** says how many MB a file in any chat can have: 100, unless you change it. It also takes keys for Anthropic and OpenRouter, for Pixel Art, Draw, Blender, Code, Reverse Engineer, Godot, Notebook, n8n and Browser: they work with Qwen Chat, but larger models are better at this. Wherever a tool uses Qwen Chat, you can choose another local model for it, on the disk or from Hugging Face, without changing the Chat tab's.

Wherever a chat has **Tools** (Chat, Assistant, and characters that are agents), AI Studio itself is one of them: "What is on my shopping list in the notebook?", "Draw the scene that we talked about", "Read this to me in a calm voice". [What the model can do with it, and what it can't](services/qwen-chat/README.md#ai-studio-as-a-tool).

## Quick start

You need:

- an NVIDIA GPU. The defaults suit 24 GB, such as an RTX 3090
- the NVIDIA driver, 570 or newer. To use Blender in the browser on the GPU, better 595 or newer: [what it needs](services/blender/README.md#what-the-computer-needs)
- Docker 28 or newer (for an older one, set `CODE_OFFLINE_MODE=nat` in `.env`) with Compose, and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
- an SSD with room for the images and the models you use. All of them together take well over 100 GB
- for Stable Audio 3, a Hugging Face account: its models have [terms to accept](services/stable-audio-3/README.md#getting-the-models) before they can be downloaded

```bash
cp .env.example .env            # optional: ports, folders, models, password, ...
docker compose up -d --build
```

Open `http://<host>:8080`, or `https://<host>:8443`, which the microphone and the pictures of Blender and the Browser tab need. The first build takes a while. Each model downloads the first time it is used, except for two that download when their service first starts: Framepack's text encoders and a Stable Diffusion checkpoint. Until then, their tabs say that the tool is not running. `docker compose logs -f framepack` shows the progress.

To run only some of the tools, name them. The others show how to start them on their tab:

```bash
docker compose up -d --build gateway qwen-chat qwen-image
```

Character and Assistant need `qwen-chat`, and for voices `qwen-tts` or `chatterbox`. Animation needs `qwen-image` and `framepack`. Face needs `wan`, and `qwen-image` only to make or change pictures of faces. Talk needs `qwen-tts` or `chatterbox`, and `qwen-image` only to change faces with words. Edit needs `qwen-chat` only to word changes better. Pixel Art needs `wan` only for its tool that animates transparent sprites. Pixel Art, Draw, Blender, Code, Reverse Engineer, Notebook, n8n and Browser need `qwen-chat` unless they use another provider. Naming `draw` also starts the two containers of ExcaliDash, `n8n` the one in which n8n runs, `browser` the one with the browser, and `blender` the two in which Blender runs. Notebook needs `chatterbox` to dictate. **Restart** needs `code`. Reverse Engineer needs `code`. Godot needs `code`, `blender` for 3D models, and `pixel-art` for sprites.

The names are `gateway` (always needed), `qwen-chat`, `character`, `assistant`, `chatterbox`, `qwen-tts`, `stable-audio`, `ace-step`, `qwen-image`, `stable-diffusion`, `pixel-art`, `draw`, `framepack`, `wan`, `animation`, `face`, `talk`, `edit`, `blender`, `code`, `reverse`, `godot`, `notebook`, `n8n` and `browser`.

## Settings

The password, **Auto Unload Models**, the largest attachment and the keys of other providers are in the web UI, behind the settings button. Everything else is in [.env.example](.env.example), with explanations: copy it to `.env`, change it, and run `docker compose up -d`. The folders are:

| Setting | Default | Holds |
|---|---|---|
| `MODELS_DIR` | `./data/models` | Downloaded models, one folder per tool |
| `OUTPUTS_DIR` | `./data/outputs` | Generated images, videos and audio, one folder per tool. `KEEP_AUDIO=0` leaves the audio out, except for the voice messages of your characters and assistants |
| `CONFIG_DIR` | `./data/config` | Chats, characters, assistants, voices, motions, animations, faces, speaking faces, video projects, 3D projects, drawings, pixel art projects, the notebook's pages with their versions, n8n's workflows and credentials, the browser's logins, tabs and add-ons, prompts, presets, settings, WebUI extensions, the certificate, and the last jobs with their results |
| `LORAS_DIR` | `./data/models/framepack-loras` | Your LoRAs for Framepack |
| `WAN_LORAS_DIR` | `./data/models/wan-loras` | Your LoRAs for Wan |
| `CHAT_MODELS_DIR` | `./data/models/my-chat-models` | Your own chat models |
| `CODE_DIR` | `./data/code` | The coding agents' files, in `work`, their settings and conversations, in `homes`, the games with their versions, in `games`, the programs to look into and what was found out, in `reverse`, and the files you attached for the agents, in `attachments` |

Stable Diffusion's checkpoints go in `MODELS_DIR/stable-diffusion/Stable-diffusion`, its LoRAs in `…/Lora`. You can add models with the file button, too, or copy them there. Afterwards, press **Look for new files** in Framepack, reload the page for the other tools, or press the refresh button next to the list in Stable Diffusion.

**Password.** Without one, anyone who can reach the ports can use everything, including reading the chats, typing into the terminals of the coding agents, running programs in n8n and using the browser where you are signed in, and can set a password. Set it in the web UI's settings, or as `AUTH` in `.env`, before you open the ports to a network you don't trust. `AUTH` counts if both are set, and can't be changed in the web UI. If you forget a password you set in the web UI, delete `CONFIG_DIR/gateway/settings.json` and run `docker compose restart gateway`.

**Keys** for Anthropic and OpenRouter are stored in `CONFIG_DIR/gateway/settings.json`, and never shown again. The gateway adds them to requests on their way out, so neither the tools nor the coding agents have them.

**Docker's socket.** The `code` service has it, because it starts containers, and restarts them for the **Restart** button. That is as much power as an administrator has. If you don't use the Code, the Reverse Engineer and the Godot tab, and can do without that button, remove `code`, `code-agent` and everything that begins with `reverse` or `godot` from `docker-compose.yml`; [what the agents themselves can reach](services/code/README.md#what-an-agent-can-and-cant-reach) is much less.

**HTTPS.** Browsers only allow microphone recording, and the pictures of Blender and the Browser tab, over https or on `localhost`. AI Studio is there at `https://<host>:8443`, too, unless you set `HTTPS=0`. List the addresses you use in `TLS_SAN`. The certificate is self-signed, so the browser warns once for AI Studio and once each for the Stable Diffusion, the Pixel Art, the Draw and the n8n tab (open them in a new tab to accept). To use your own certificate, put `server.crt` and `server.key` in `CONFIG_DIR/gateway/tls`.

**Without internet.** Once the images are built and the models you use are downloaded, nothing needs the internet. If the machine is never online, set `OFFLINE=1` so that the tools don't try. Only the chat's web tools, the models of other providers, and most of what coding agents download need a connection.

## API

`http://<host>:8080/docs` documents every endpoint and lets you try it; `/openapi.json` is the same for code generators. Each tool has its own prefix:

| Prefix | Tool |
|---|---|
| `/v1` | Qwen Chat, for programs made for OpenAI's or Anthropic's API |
| `/api/qwen-chat` | Qwen Chat: chats, files, saved instructions |
| `/api/character` | Characters, their chats and memories. `POST /api/character/chats/{id}/messages` with `"wait": true` returns the reply, and `…/turn` lets a character speak without a message from you. `…/generate` lets the characters play out a story by themselves |
| `/api/assistant` | Assistants for your own apps, their chats and memories. `POST /api/assistant/chats/{id}/messages` streams the reply, or returns it whole with `"stream": false` |
| `/api/chatterbox`, `/api/qwen-tts` | Speech. The answer is the audio; its details are in the `X-TTS-Metadata` header |
| `/api/stable-audio`, `/api/ace-step` | Sound effects and music. The answer is the audio, as for speech. `POST /api/ace-step/write` writes a song's description and lyrics |
| `/api/qwen-image`, `/api/framepack`, `/api/wan` | Images and video. The answer is a job to poll, or add `wait=true` to get it when it is done |
| `/api/animation` | Animation projects. `POST /api/animation/projects/{id}/run` does all the work, or goes up to one step |
| `/api/face` | Projects that change a face in a video. `POST /api/face/projects/{id}/run` does it, `/try` only for a short part |
| `/api/talk` | Faces that speak. `POST /api/talk/faces/{id}/clips` with a `text` makes the video, and `GET …/screen` is a page with the face, for your own apps |
| `/api/edit` | Video projects. `POST /api/edit/projects/{id}/changes` with a `prompt` changes up to five seconds of a video, `/export` makes the finished one |
| `/api/blender` | 3D projects. `POST /api/blender/projects/{id}/run` with a `prompt` builds or changes the scene, `GET …/versions/latest/files/fbx` downloads it. `POST …/desktop` opens the project in the Blender that you can see and use |
| `/api/code` | Coding agents: start and stop them, give them files with `POST …/attachments`, read their terminal and type into it, also over a WebSocket |
| `/api/reverse` | Reverse engineering. `POST /api/reverse/projects` with a `question` and an `agent` begins, `POST …/targets` adds programs, `GET …/findings` has what was found out |
| `/api/godot` | Games: have them written, save versions, export them. `POST /api/godot/games/{id}/builds` with a `platform` makes the files, `PUT …/link` lets others play. Only shared games need no password |
| `/api/pixel-art` | Pixel art. `POST /api/pixel-art/tools/{tool}/run` runs one of SpriteKiln's tools, `/projects/{id}/run` with a `prompt` has a model choose and use them |
| `/api/draw` | Drawings. `POST /api/draw/drawings/{id}/run` with a `prompt` has a model draw or change something |
| `/api/notebook` | Pages in Markdown and their history. `POST /api/notebook/run` with a `prompt` and a `page` has a model work on them |
| `/api/n8n` | n8n's workflows, for other programs and AI services: build, switch on and run them, and read what came out. `POST /api/n8n/workflows/{id}/ask` with a `prompt` has a model build one, and `/api/n8n/mcp` is the same as tools for the Model Context Protocol |
| `/api/browser` | The browser. `POST /api/browser/ask` with a `prompt` has a model do something in it, `/api/browser/tools/{name}` does one thing, such as opening a page, `/api/browser/files` has the downloads, and `/api/browser/mcp` is the same as tools for the Model Context Protocol |
| `/api/stable-diffusion` | The WebUI's API (its `/sdapi/v1`), and `/api/stable-diffusion/controlnet` |

```bash
S=http://localhost:8080

curl $S/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"messages": [{"role": "user", "content": "Why is the sky blue?"}]}'

curl $S/api/chatterbox/tts/turbo -F text="Oh, that's hilarious! [chuckle]" -o speech.wav

curl $S/api/stable-audio/audio/generate -F prompt="heavy wooden door creaks open" -F duration=4 -o door.wav

curl $S/api/ace-step/music/generate -F caption="upbeat funk, slap bass" -F instrumental=true -F duration=60 -o funk.wav

curl $S/api/qwen-image/generate -F prompt="a red fox in the snow" -F wait=true

curl $S/api/framepack/generate -F prompt="the fox looks up" -F image=@fox.png -F seconds=5

curl $S/api/wan/animate -F image=@knight.png -F video=@sword-swing.mp4

curl $S/api/stable-diffusion/txt2img -H 'Content-Type: application/json' -d '{"prompt": "a red fox"}'
```

### Jobs

A request like the ones above is lost when its client disconnects before the answer has begun. As a job, it isn't: put `jobs/` into the address of any `POST` and leave the rest as it is. The answer comes at once, and the job goes on by itself, in turn with all others. Jobs that wait also survive a restart of AI Studio.

```bash
curl $S/api/jobs/chatterbox/tts/turbo -F text="Hello there"     # {"id": "5f0c…", "status": "queued", …}
curl $S/api/jobs/5f0c…                                          # how it is going
curl "$S/api/jobs/5f0c…/result?wait=true" -o speech.wav         # what /api/chatterbox/tts/turbo would have answered
curl -X POST $S/api/jobs/5f0c…/cancel
```

| Endpoint | |
|---|---|
| `POST /api/jobs/{tool}/…` | Start a job: any `POST` of a tool, also `/api/jobs/v1/…`. The headers `X-Job-Label`, `X-Job-Text` and `X-Job-Tag` give it a name, a description, and a mark to find it by (percent-encoded if it isn't plain ASCII) |
| `GET /api/jobs` | The jobs, newest first. Filters: `service`, `tag`, `status` (`active`, `finished`, or one of a job); also `limit` and `offset` |
| `GET /api/jobs/{id}` | One job. `?wait=true` answers when it is finished |
| `GET /api/jobs/{id}/result` | The tool's own answer. `?wait=true` waits for it, and passes on one that comes bit by bit, such as a chat reply, as it comes |
| `POST /api/jobs/{id}/cancel` | Cancel it: take it out of the line, or stop it at its next step |
| `DELETE /api/jobs/{id}` · `DELETE /api/jobs` | Take one out of the list, and cancel it if it isn't finished · all finished ones, or those that match `service`, `tag` and `status` |

A job looks like this:

```json
{"id": "5f0c…", "service": "chatterbox", "path": "/api/chatterbox/tts/turbo", "label": "", "text": "", "tag": "",
 "status": "running", "progress": {"step": 2, "total": 5}, "message": "Speaking", "position": 0, "error": null,
 "created": 1798265078.6, "started": 1798265081.9, "finished": null, "freed": "Qwen Image", "warning": null,
 "jobs": [], "result": null, "outputs": []}
```

- `status` is `queued`, `running`, `done`, `error` (with the reason in `error`) or `cancelled`. While it is queued, `message` says what it waits for, and `position` is its place in the line.
- `progress` counts what the tool counts: steps of a picture, parts of a text, videos. `total` is 0 while nobody knows how much there will be, as for a single sentence.
- `result` has the `url`, `type` and `size` of the answer, and in `meta` what is otherwise in `X-TTS-Metadata`. `outputs` has the addresses of the sounds, pictures and videos.
- `jobs` is what tools with a queue of their own say about the work: Qwen Image, Framepack, Wan, Talk and Edit their jobs, with seeds and, except for Talk, previews, and Animation, Face, Blender and Character the state of the project or chat. Work that was started there without `/api/jobs` is listed too, except Character's.

The last 200 finished jobs are kept, with at most 2 GB of answers. Removing one, or a job that is pushed out by newer ones, doesn't delete files in the outputs.

**Your own client** can do all that the web UI does: it has no other way in than this API (only the Stable Diffusion, Pixel Art, Draw and n8n tabs show web UIs of their own). A tool's page is made of its own endpoints under its prefix, for what there is to choose from and to manage, `/api/jobs` for the work, `/api/status`, `/api/files` and `/api/settings`. `/openapi.json` describes all of them for code generators. Programs, scripts and apps can connect from anywhere the port can be reached. A web page can only if it is served from AI Studio's own address, for example through the same reverse proxy: requests that change something and come from another website are refused, so that no page you visit can use your AI Studio.

### The gateway's own endpoints

| Endpoint | |
|---|---|
| `GET /api/status` | The GPU's memory, and for each tool whether it runs, works, waits or has models loaded; and how many jobs wait or run |
| `POST /api/unload` | Unload every tool. `?wait=true` lets running work finish first; otherwise busy tools are skipped. `?keep=qwen-chat` leaves one alone |
| `POST /api/services/{id}/unload` | Unload one tool |
| `POST /api/restart` | Restart all containers of AI Studio. Ask `/api/health` until `started` is another one |
| `GET /api/settings` · `PATCH /api/settings` | The settings · change them: `{"auto_unload": false}`, `{"attachment_mb": 250}`, `{"password": "..."}` (empty for none), `{"keys": {"anthropic": "..."}}` (also `openrouter`; empty removes one) |
| `GET /api/providers` · `GET /api/providers/{id}/models` | Whether there is a key for Anthropic and OpenRouter · their models |
| `GET /api/files` | The files all tools have made. Filters: `service`, `kind` (`image`, `video`, `audio`, `folder`, `other`), `search`; also `sort`, `limit` and `offset` |
| `GET /api/files/content/{path}` · `/thumbnail/{path}` | A file (`?download=true` to save it) · a small version of a picture |
| `POST /api/files/zip` | Several files as one zip: `paths` (JSON list), or all that match the filters |
| `POST /api/files/delete` | Delete files: `{"paths": ["qwen-image/3f2a/0.png"]}` |
| `DELETE /api/files` | Delete all files, or all that match the filters |
| `GET /api/models` | The models on the disk, their sizes, the free space, and in `places` the folders for your own. Filters: `service`, `search`; also `sort` |
| `GET /api/models/files/{path}` · `PUT` | Download a model, as a zip if it has several files · add one of your own: `curl -T walk.safetensors $S/api/models/files/wan-loras/` |
| `POST /api/models/delete` | Delete models: `{"paths": ["wan-loras/walk.safetensors"]}`. Their tools are unloaded first; those of a tool that is working stay |

A request that had to unload others says so in the `X-GPU-Freed` header. The header `X-Free-GPU: 0` or `1` decides for one request whether they are unloaded, whatever the setting is.

If a password is set, send it with every request, or a 401 comes back:

```bash
curl $S/api/status -H 'Authorization: Bearer the-password'
```

It also works as the API key of programs made for OpenAI's or Anthropic's API, and with basic auth (`curl -u name:password`; any name, unless `AUTH` has one).

## How it works

```
browser, scripts ──► gateway ──► qwen-chat, chatterbox, qwen-tts, stable-audio, ace-step, qwen-image,
                      │   ▲        stable-diffusion, pixel-art, framepack, wan, talk, edit
                      │   │          one container each, not reachable from outside
                      ▼   │
                    character, assistant, animation, face,       no models: they ask the others through the gateway,
                    draw, notebook, n8n, browser, blender,       all from draw on also Anthropic and OpenRouter
                    code, reverse, godot
                       │       │     │
                       │       │     └─► godot-worker, without a network
                       │       └─► a container for each agent, in a network away from the others
                       └─► blender-worker and blender-desktop, without a network
```

- Requests for the same tool run together. One for another tool waits for running work, also for image and video jobs that go on after their request has returned, then has the other tools unload. With **Auto Unload Models** off, it starts at once and unloads nothing. If the GPU's memory isn't enough for both, one of them fails: press **Unload models** and try again.
- The gateway keeps the jobs. It sends each request when it is its turn and stores the answer, so no client has to stay connected. The web UI's queues are only a view of that list. Audio tools make one job after the other; the others have queues of their own, which the gateway follows.
- Requests that don't need a model, such as reading a list or a finished picture, never wait and unload nothing.
- Character and Assistant have no models and never need the GPU themselves. They ask Qwen Chat for the words and a speech tool for the voice, and each of these requests gets its turn like any other. For them, these two stay loaded side by side: the chat model [leaves room](services/character/README.md#speed) for the speech model. Animation asks Qwen Image and Framepack, and Face asks Wan and Qwen Image, one after the other.
- Talk has a model of its own and asks a speech tool for the voice. With the quality Live, and for faces in videos, these two stay loaded side by side as well.
- Edit has a model of its own, and keeps nothing on the GPU after a change. Its finished videos are made on the processor, so they wait for nobody.
- The Stable Diffusion WebUI works over a connection the gateway can't look into, so it asks for its turn itself. The buttons that its extensions add, such as ControlNet's preprocessor preview, don't ask. If one runs out of memory, press **Unload models** first.
- Pixel Art asks for its turn itself, too, once its models are downloaded, and gives the GPU back between two runs. When its model in the chat is Qwen Chat, the two take turns.
- Draw talks to ExcaliDash's server, `draw-backend`. Its web UI, `draw-web`, reaches the browser through the gateway on a port of its own, behind the same password. Neither has a port outside.
- n8n runs in `n8n-server`, as root, and the `n8n` service builds workflows in it. The two are in a network with only the gateway, which shows n8n's web UI on a port of its own, as for Draw. Workflows ask for the models there, as jobs like all others. n8n takes about 0.5 GB of memory.
- The Browser tab shows the browser in `browser-chromium`, which is away from the other services: it reaches the internet, but neither the local network nor AI Studio. It is drawn on the processor, and closes by itself when nobody has used it for half an hour.
- The Blender that you see in the browser draws on the GPU, whoever's turn it is, and models make do with the memory that is left. It closes by itself when nobody has looked at it for half an hour.
- A tool that has used the GPU keeps a few hundred MB of it until its container stops. `docker compose stop <name>` frees that too.

## Coming from the separate apps

Copy what the old containers kept in their volumes, so nothing is downloaded again. Do this before you start AI Studio for the first time, with the old apps stopped (`docker volume ls` lists their volumes):

```bash
docker compose run --rm init      # makes the folders

copy() { docker run --rm -v "$1":/from:ro -v "$(realpath "$2")":/to busybox sh -c 'cp -a /from/. /to/ && chown -R 1000:1000 /to'; }

copy poly-chatterbox_models              data/models/chatterbox
copy poly-chatterbox_library             data/config/chatterbox/library
copy poly-chatterbox_prompts             data/config/chatterbox/prompts
copy poly-qwen-tts_models                data/models/qwen-tts
copy poly-qwen-tts_library               data/config/qwen-tts
copy poly-qwen-chat_models               data/models/qwen-chat
copy poly-qwen-chat_chats                data/config/qwen-chat
copy poly-qwen-image_models              data/models/qwen-image
copy poly-qwen-image_outputs             data/outputs/qwen-image
copy poly-framepack-studio_state         data/config/framepack
copy poly-framepack-studio_models        data/models/framepack
copy poly-framepack-studio_outputs       data/outputs/framepack
copy poly-stable-diffusion-webui_data    data/config/stable-diffusion
copy poly-stable-diffusion-webui_models  data/models/stable-diffusion
copy poly-stable-diffusion-webui_outputs data/outputs/stable-diffusion
```

The copies need as much disk space again until you delete the old volumes.

## Updating

```bash
git pull
docker compose up -d --build
```

The WebUI's Python packages are in a volume, so that those of extensions you install survive. When an update changes them, remove that volume and it is filled from the new image: `docker compose rm -sf stable-diffusion && docker volume rm ai-studio_stable-diffusion-packages`.

## Development

```
services/<name>/         everything of one tool: its server, tests, Dockerfile,
    ui/                    its part of the web UI,
    service.json           and how the gateway reaches it
services/common/         Python code that several services share: talking with a model that has tools, and attachments
gateway/                 the front door: proxy, turns on the GPU, jobs, status, API documentation, password, https
web/                     what the tools' web UIs share: the frame, components, jobs, API client
```

The web UI is React with Vite, Tailwind and shadcn/ui. The gateway and the services are Python with FastAPI. To work on them without Docker or a GPU:

```bash
npm install
npm run build                                                  # what the gateway serves
cd gateway && uv run python -m gateway                         # http://localhost:8080
npm run dev                                                    # the web UI with live reload, against that gateway

# A service with a stand-in for its model, and the gateway told where it is:
cd services/chatterbox && uv run chatterbox --backend mock serve --port 8101
CHATTERBOX_URL=http://127.0.0.1:8101 uv run python -m gateway  # in gateway/
```

`<ID>_URL` works for every service: `QWEN_CHAT_URL`, `CHARACTER_URL`, `ASSISTANT_URL`, `QWEN_TTS_URL`, `STABLE_AUDIO_URL`, `ACE_STEP_URL`, `QWEN_IMAGE_URL`, `FRAMEPACK_URL`, `WAN_URL`, `ANIMATION_URL`, `FACE_URL`, `TALK_URL`, `EDIT_URL`, `BLENDER_URL`, `CODE_URL`, `REVERSE_URL`, `GODOT_URL`, `NOTEBOOK_URL`, `PIXEL_ART_URL`, `BROWSER_URL`, `N8N_URL`, `DRAW_URL`, `STABLE_DIFFUSION_URL`. For the last three, `N8N_EMBED_URL`, `DRAW_EMBED_URL` and `STABLE_DIFFUSION_EMBED_URL` say where the web UI is that their tab shows.

Tests, none of which need a GPU:

```bash
npm test && npm run typecheck
cd gateway && uv run pytest                      # also checks docker-compose.yml, .env.example and the Dockerfiles
cd services/chatterbox && uv run pytest          # the same for qwen-tts, stable-audio-3, ace-step, qwen-chat, character, assistant, animation, face, talk, edit, pixel-art, draw, blender, code, reverse, godot, notebook, n8n, browser and common; the others: see their README
```

**When a service's API changes**, save its new description over `openapi.json`: that copy documents the service in `/docs` while it isn't running. New endpoints that don't use the GPU belong in `light` in `service.json`; every other `POST` waits for its turn and unloads the other tools.

**To add a service**, give it a folder in `services/` with a Dockerfile, a `service.json` and a `ui/`, add it to `web/src/tools.ts` and `docker-compose.yml`, and let it answer `POST /api/unload`. If it has no models of its own, set `"gpu": "(?!)"` in `service.json`; it reaches the other services at `http://gateway:8090`, under the same paths as outside. If a model does the work in a conversation, [services/common](services/common/README.md) has most of what it takes. If it brings a web UI of its own, `embed` in `service.json` shows it on its tab; add its ports to `docker-compose.yml` and `gateway/Dockerfile`. The file manager shows what it writes to `OUTPUTS_DIR/<id>`. If it only sends its results, name their paths in `saves` in `service.json`, and the gateway stores them. Its models are what is in `MODELS_DIR/<id>`; `own_models` names folders to which people can add their own. `jobs` in `service.json` says how the gateway asks for the progress of a request and cancels it: see `Rule` in [services.py](gateway/src/gateway/services.py). Without it, the service's requests can be jobs as well, but nobody sees how far they are, and cancelling only hangs up. `open` names paths that can be read without the password; only use it for addresses that nobody can guess. What it has in its `openapi.json` is also what models in a chat can use. `off_limits` in `service.json` takes away from that: a pattern for the method and the path, such as `"POST /api/instances.*"`, for what somebody could do harm with who only controls the text that a model reads. `tools` adds shortcuts for what people ask for often; keep them few, because every reply has to read them.
