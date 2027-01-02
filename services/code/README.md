# Code

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/code/…`, and `http://<host>:8080/docs` documents them all.

Runs [Claude Code](https://code.claude.com/docs) and [OpenCode](https://opencode.ai), as many as you like, each in a container of its own. You use them in the browser, in their real terminal. They go on when you close the page, and several browsers can look at the same one. The [Godot service](../godot/README.md) has its games written by these agents, and [Reverse Engineer](../reverse/README.md) has them look into programs; you find those in their tabs.

**Set a password for AI Studio first** (the settings button at the top right). Whoever can open AI Studio can type into these terminals.

## Models

| Choice | What it uses |
|---|---|
| Qwen Chat | The model in the Chat tab, or any other you choose: one that is on the disk, or one from Hugging Face by its name. Without internet and free. Its requests take turns on the GPU with the other tools. It holds `CHAT_CONTEXT` tokens (64K by default), which is little for this kind of work |
| Anthropic, OpenRouter | Your key from AI Studio's settings. The agents never get to see it: they have a token of their own that is only good for asking models through this service |
| Sign in inside of it | Whatever the agent offers itself, such as a Claude subscription: `/login` in Claude Code, `/connect` in OpenCode. The sign-in is kept in the home folder |

## Folders

Every instance has two folders in `CODE_DIR` (`./data/code`). They stay when it is stopped or deleted:

- `work/<name>`: the files it works on. Choose the same one for two instances, and they work on the same files. A new one can start with a Git repository.
- `homes/<name>`: settings, sign-ins, skills, conversations, and what the agent installs with `npm install -g` or `uv tool install`. Usually all instances share `default`.

To work on a project you have, put it into `CODE_DIR/work/` with a name of small letters, digits, dots and dashes, and give it to user 1000 (`chown -R 1000:1000`). For private repositories, sign in once in an instance with `gh auth login`, or make a key with `ssh-keygen`.

An instance that is started again gets a new container and goes on with the last conversation in its folder. That is also how it gets a new version: change `CLAUDE_CODE_VERSION` or `OPENCODE_VERSION` in `.env`, run `docker compose build code-agent reverse-agent godot-agent`, and start it again. The containers have Node.js, Python with uv, a C compiler, Git with LFS, `gh` and ripgrep. What else is needed from Debian's packages goes in [agent/Dockerfile](agent/Dockerfile).

**In the terminal**, the mouse wheel scrolls back, and text you select there is copied. Hold Shift (Option on a Mac) to select as in any other page. The box below the terminal is for longer texts and for phones.

**To give an agent files**, such as pictures, PDFs, logs or data, use the paper clip next to that box, drop them anywhere on the terminal, or paste a picture into the box. The agent gets them in `/attachments`, where it can read but not change them, and what you write tells it their names. That works for both agents, and for a shell, where the paths are typed. They are in `CODE_DIR/attachments` and are deleted with the instance. An instance that has been running since before an update of AI Studio that brought this has to be started again once.

Whether an agent can look at a picture depends on its model.

## What an agent can and can't reach

An agent runs as a normal user without any special rights, in a network away from the other services. It can reach its two folders, the files you attach, the internet, and your local network, like any program on this computer. It can't reach Docker, your keys or this service's API. With **Work without asking** it does everything on its own, so give it only folders you have a copy of.

It can also open AI Studio's own port like everyone else in your network. That is the second reason for a password.

**Offline** (`"offline": true`, and a switch in the Reverse Engineer tab) puts an agent into another network, from which it only reaches this service, and through it its model. An agent that signs in by itself can't be offline. What the others read still goes to their provider, and some providers let their models search the web. Keeping the agent away from this computer's own ports, too, takes Docker 28 or newer: see `CODE_OFFLINE_MODE` in `.env.example`.

This service itself has Docker's socket, because it has to start containers. It also restarts AI Studio's own containers with it, when you press **Restart**: `POST /api/restart`. The agents' containers go on meanwhile. Anyone who takes it over controls the whole computer. If you don't use the Code, the Reverse Engineer and the Godot tab, remove `code`, `code-agent`, `reverse`, `reverse-agent`, `godot`, `godot-worker` and `godot-agent` from `docker-compose.yml`.

Stop the instances before `docker compose down`: otherwise they keep running, and Docker can't remove their network. They start again by themselves after a restart of the computer.

## API

```bash
S=http://localhost:8080/api/code

curl $S/instances -H 'Content-Type: application/json' -d '{"name": "Fix the tests", "cli": "claude", "provider": "local", "clone": "https://github.com/you/project.git", "auto_approve": true}'
curl $S/instances/<id>/input -H 'Content-Type: application/json' -d '{"text": "Run the tests and fix what fails"}'
curl "$S/instances/<id>/output?lines=500"
curl -X POST $S/instances/<id>/stop
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/options` | The folders there are, and in `problem` why nothing can be started, if so (`game_problem` for games, `reverse_problem` for reverse engineering) |
| GET / POST | `/api/instances` | All of them · a new one: `name`, `cli` (`claude`, `opencode`, `shell`), `provider` (`local`, `anthropic`, `openrouter`, `own`), `model`, `auto_approve`, `offline`, `work`, `home`, `clone`, `git_name`, `git_email`, `prompt` (what to begin with), `game` (for the Godot service) and `reverse` (for Reverse Engineer) |
| GET / PATCH / DELETE | `/api/instances/{id}` | One · change its `name` or `setup` · stop and delete it, but not its folders |
| POST | `…/start` · `…/stop` | Start it, again if it is running · stop it |
| GET | `…/output?lines=200` | The text in the terminal, with that much of what has scrolled away |
| POST | `…/input` | Type `text`, then Enter (`"enter": false` leaves that out). `attachments` are names of attached files to tell it about. Or press a `key` such as `Escape` or `C-c` |
| GET / POST | `…/attachments` | The files it was given · give it `files` |
| DELETE | `…/attachments/{name}` | Delete one |
| POST | `/api/restart` | Restart all containers of AI Studio, this one last. From outside, use the gateway's `/api/restart` |
| WebSocket | `…/terminal?cols=120&rows=32` | The terminal: binary messages both ways, and `{"cols": 100, "rows": 30}` as text when its size changes |

## Development

```bash
uv run pytest                 # with a stand-in for Docker
DOCKER_HOST=unix:///var/run/docker.sock uv run code serve --port 8105
```

Layout: `src/code_studio/` contains `instances.py` (the list and the containers), `docker.py` (Docker's API), `relay.py` (the way to the models), `rea.py` (the tools for reverse engineering), `restart.py` (restarts AI Studio's containers), `models.py` and `app.py` (FastAPI). `agent/` has the images of the agents, one of them with Godot and one with REA and Ghidra: tmux keeps the terminal, `session` starts the agent in it.
