# Godot

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/godot/…`, and `http://<host>:8080/docs` documents them all.

Makes games with [Godot](https://godotengine.org) 4.8. You say what kind of game you want, and a coding agent writes it, tries it out and corrects it. You play it in the browser, say what should be different, share it with a link, and export it.

1. **Describe the game**, and attach sketches, notes or pictures if you have some. The agent begins with that. It is Claude Code or OpenCode, as in the [Code tab](../code/README.md), in its real terminal, with Godot in its container.
2. **Watch, or don't.** It goes on when you close the page. Tell it more at any time, also with [files](../code/README.md#folders).
3. **Play it** in the tab "Play & export", as it is right now or as it was in any version. If Godot finds errors, one button gives them to the agent.
4. **Share or export it.**

**Set a password for AI Studio first** (the settings button at the top right). Whoever can open AI Studio can type into the agents' terminals.

## Who does the work

The agent has the same choices as in the Code tab: Qwen Chat on this machine, your Anthropic or OpenRouter key, or a sign-in of its own. Games are hard for small models. With Qwen Chat, you can choose another local model than that of the Chat tab. Ask for something simple, one step at a time; `CHAT_CONTEXT` limits how much it can keep in mind.

With **Work without asking**, the agent writes and tries things without asking you each time, which suits games. It can reach its game, its home folder, the internet and your local network.

What the agent can do beside writing files is a command in its container, `studio`:

| | |
|---|---|
| `studio check` | Imports the assets, runs the game without a window, and shows its errors |
| `studio look` | Takes pictures of the running game, which the agent then looks at |
| `studio save "title"` | Saves a version |
| `studio model "name" "description"` | Has a 3D model built or changed |
| `studio sprite "name" "description"` | Has pixel art made or changed: sprites, animations, tiles |

It also has the descriptions of all of Godot's classes, because models know older versions better. `AGENTS.md` in each game explains all this to it. You can change that file: it belongs to the game. A game that is older than one of these commands doesn't have it in there: tell its agent to look at `studio --help`.

## 3D models

The [Blender service](../blender/README.md) builds them, each in a project of its own that you also find in the 3D tab. The agent orders what it needs. You can order some too, take one over that you made in the 3D tab, or open one there and change it by hand; **Take over** then brings it into the game. They are in the game's folder `models` as `.glb`.

Who builds them can be somebody else than the agent: the button at the top of the tabs "3D models" and "Pixel art" chooses, for both. To begin with, it is the agent's provider and model, or Qwen Chat.

## Pixel art

The [Pixel Art service](../pixel-art/README.md) makes it. As with 3D models, each order is a project of its own there, the agent orders what it needs, and so can you. **Take over** brings what you had changed there into the game, and **New pixel art** also takes anything from the Pixel Art tab's history. The files are in the game's folder `pixel_art`.

- **Several things in one order**, such as three potions, match each other, and are made much faster than one by one: the models are only loaded once.
- **Animations** are a sheet (`.png`) with a `SpriteFrames` resource (`.tres`), which an `AnimatedSprite2D` plays as it is.
- **The same character** in another picture or movement: `--like` (**Start from** in the dialog) begins with a sprite that is there.

The models that draw are SpriteKiln's. They need the GPU and download when they are first used, 21 GB and more. An agent on Qwen Chat, the model that uses SpriteKiln, and SpriteKiln itself take turns on the GPU, so this takes a while.

## Versions

Every version is a commit in a Git repository. The agent saves one when something works, **Save version** does it too, and what was forgotten is saved when nothing has changed for `GODOT_AUTOSAVE_MINUTES`. Going back to a version makes a new one, so nothing is lost.

A game is in `CODE_DIR/games/<game>`:

| | |
|---|---|
| `project/` | The game. You can open it with the Godot editor, on this machine or after downloading it as a ZIP |
| `history.git/` | Its versions, an ordinary Git repository: `git clone history.git`, or add a remote and push it |
| `builds/`, `previews/`, `sprites/` | What was exported, pictures of the versions, and the pixel art as it was made |

`git log`, `git diff` and so on work in `project/`, for the agent as well. But the agent can only read the repository: versions are made by this service. That way, nothing that a model writes can change how Git works outside of its container.

An addon with a Git repository of its own can't be in a version. Delete the `.git` in it.

## Playing and sharing

A game runs in the browser without anything to install. It is drawn by your computer, not by this one, with Godot's Compatibility renderer (WebGL 2).

The speaker above the game mutes it while you play, and stays as you left it for all games. The game itself goes on and keeps its own volume settings. It is for you only: a shared game starts with sound.

**Share it** gives what you are playing an address. Everyone who has it and can reach this server can play, without a password. The address stays the same when you put a newer build there, and **Take it back** ends it. To let people in from the internet, the server has to be reachable from there: then set a password before, or upload the export instead, for example to [itch.io](https://itch.io) (as an HTML game).

Browsers run these games like a page from another website, because a model wrote them: they can't see or change anything in AI Studio. That has one consequence: what a game saves is gone when its page is closed. In an exported game it stays. Sound works best over https.

## Exports

| For | What you get |
|---|---|
| Web page | A ZIP to put on any web server. It needs no special settings there |
| Windows | One `.exe`. Windows warns about it, because it isn't signed |
| Linux | One program, for 64-bit PCs |
| macOS | An app for both kinds of Mac. Apple hasn't checked it, so it has to be allowed the first time |

There is no export for Android and iOS: Android needs Google's SDK, whose licence you have to accept yourself, and iOS needs a Mac with Xcode. Download the project and export it with the Godot editor there. The same goes for signing.

`export_presets.cfg` in the game says how it is exported. The agent, or you, can change that: icons, names, versions.

## Three containers

- `godot` has the games and this API. It runs nothing that a model wrote.
- `godot-worker` exports games and takes the pictures. Godot runs parts of a game for that, so this container has no network, none of your folders, and no keys: only a socket. Each export begins with an empty folder, and everything that is left is ended afterwards. `GODOT_MEMORY` limits its memory, `GODOT_TIMEOUT` the time.
- `godot-agent` only builds the image for the agents. The Code service starts them: [what they can and can't reach](../code/README.md#what-an-agent-can-and-cant-reach). An agent here can also save versions of its own game and order 3D models and pixel art for it, and nothing else.

None of them uses the GPU. The first build downloads Godot's export templates, 1.3 GB.

## API

```bash
S=http://localhost:8080/api/godot

curl $S/games -H 'Content-Type: application/json' -d '{"name": "Fox Island", "description": "A fox collects apples on an island", "agent": {"cli": "claude", "provider": "anthropic", "auto_approve": true}}'
curl $S/games/fox-island                                         # versions, models, sprites, builds
curl $S/games/fox-island/models -H 'Content-Type: application/json' -d '{"name": "Apple", "description": "A red apple with a leaf, 10 cm"}'
curl $S/games/fox-island/sprites -H 'Content-Type: application/json' -d '{"name": "Fox", "description": "A fox from the side, looking right, 32x32"}'
curl $S/games/fox-island/builds -H 'Content-Type: application/json' -d '{"platform": "windows"}'      # until its state is ready
curl -OJ $S/games/fox-island/builds/<build>/file
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The platforms, and in `problem` why nothing can be exported, if so |
| GET / POST | `/api/games` | All games · a new one: `name`, `description`, `agent` (as for `POST /api/code/instances`), `assets` (who makes 3D models and pixel art: the `settings` of a project in Blender or Pixel Art), and `start`: `false` leaves the agent waiting until it has its files |
| GET / PATCH / DELETE | `/api/games/{id}` | Everything about one · change `name` or `assets` · delete it with its versions, its builds and its agent |
| POST | `…/agent` | Another agent. To write to it, use the Code service with the ID in the game's `agent` |
| GET / POST | `…/versions` | The versions · save one: `title` |
| POST | `…/versions/{version}/restore` | Go back to it |
| GET | `…/versions/{version}/preview` · `…/project` | A picture · the Godot project as a ZIP |
| GET / POST | `…/models` | The 3D models · order or change one: `name`, `description`; or take over a `project` of the Blender service |
| POST / DELETE | `…/models/{slug}/update` · `…/models/{slug}` | Take over changes from the Blender service · remove it from the game |
| GET / POST | `…/sprites` | The pixel art · order or change some: `name`, `description`, `like` (another one to start from); or take over a `picture` of the Pixel Art service, such as `12.1` |
| POST / DELETE | `…/sprites/{slug}/update` · `…/sprites/{slug}` | Take over changes from the Pixel Art service · remove it from the game |
| GET | `…/sprites/{slug}/pictures/{number}` | A picture, as it was made |
| POST | `…/builds` | Export it: `platform` (`web`, `windows`, `linux`, `macos`), `version` (empty: as it is now) |
| GET | `…/builds/{build}/file` | Download that |
| PUT / DELETE | `…/link` | Let everyone play a `build` for browsers, at `link.url` · take it back |
| GET | `/api/play/{token}/index.html` | Play. The only path that needs no password |

`{version}` is the commit, or `latest`.

## Development

```bash
uv run pytest                 # with stand-ins for Godot, Blender, Pixel Art and the agents

# The real Godot, on Linux with xvfb, and with its export templates in ~/.local/share/godot/export_templates:
GODOT=~/Godot_v4.8-stable_linux.x86_64 uv run pytest tests/test_worker.py

GODOT=~/Godot_v4.8-stable_linux.x86_64 python worker/server.py --listen tcp://127.0.0.1:8109
GODOT_WORKER_URL=tcp://127.0.0.1:8109 GATEWAY_URL=http://127.0.0.1:8090 uv run godot-studio serve --port 8110
```

Layout: `src/godot_studio/` contains `studio.py` (what happens to a game, and saving by itself), `store.py` (the games and their folders), `history.py` (Git), `builds.py` (exports, playing, pictures), `assets.py` (what other services make, and 3D models), `sprites.py` (pixel art), `mute.js` (goes into the page of a game), `gateway.py` and `worker.py` (the ways to the other services and to Godot), and `app.py` (FastAPI). `template/` is what a new game begins with; `guide.md` in it becomes `AGENTS.md`. `worker/` is the container with Godot: `server.py` takes the jobs, and `job.py` does one. `agent/studio` is the agents' command; the rest of their image is in [services/code/agent](../code/agent/Dockerfile).

For a new version of Godot, change `GODOT_VERSION` and the checksums in both Dockerfiles, and the version in `template/`; the gateway's tests compare them.
