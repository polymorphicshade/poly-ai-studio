# Reverse Engineer

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/reverse/…`, and `http://<host>:8080/docs` documents them all.

Finds out what programs do. You add a program and say what you want to know. A coding agent reads it with [REA](https://github.com/morluto/rea) and [Ghidra](https://github.com/NationalSecurityAgency/ghidra), follows its code, and writes down what it finds and where.

1. **Make a project** with the files to look into, and ask your question. The agent is Claude Code or OpenCode, as in the [Code tab](../code/README.md), in its real terminal, with REA and Ghidra in its container.
2. **Watch, or don't.** It goes on when you close the page. Ask it more at any time.
3. **Read the findings** in the tab of that name, also while it works. What else it makes, such as scripts and unpacked files, is under **Files**.

**Set a password for AI Studio first** (the settings button at the top right). Whoever can open AI Studio can type into the agents' terminals.

Only look into programs that you are allowed to: your own, those whose licence or your country's law lets you, or those made for practice.

## What it can look into

- **Programs for Windows, Linux and macOS** in machine code, such as `.exe`, `.dll`, `.so`: Ghidra turns them back into something like C, without the original names.
- **.NET programs**: REA lists their types, methods and references. There is no decompiler for C# here yet.
- **Archives and installers**: the agent unpacks those that 7-Zip knows.
- With Claude Code and Qwen Chat, Anthropic or a sign-in of its own, also JavaScript and Electron apps, Android packages, recordings of network traffic, and many other kinds of files. Claude Code looks up REA's tools one by one when it needs them. The others get the descriptions of all tools with every request, which take about 25,000 tokens, so they only have those for programs.

It only reads. Nobody watches a program while it runs, and programs that are packed or encrypted show little until they do. REA's tools that start programs are turned off, and the agent is told not to run anything. It has a shell, though, so a Linux program could run in there after all: that is why it is offline.

## Who does the work

The agent has the same choices as in the Code tab. This is hard work for a small model. With Qwen Chat on this machine, ask about one thing at a time, such as "How does it check the password?", and begin with small programs. `CHAT_CONTEXT` limits how much it can keep in mind. Check what matters: a model can misread code and still sound sure. The findings name the addresses for that.

With Qwen Chat, your files and everything about them stay on this machine. With any other choice, what the agent reads in them goes to that provider.

## Staying offline

**Keep it offline** is on for a new agent: it then reaches only its model, through AI Studio. No internet, no local network. So nothing that stands in a program can make it send anything away, and a program that does run can't either. Some providers let their models search the web on their side, which this can't prevent.

An agent that signs in by itself needs the internet and can't be offline. The agents here have a home folder of their own, `homes/reverse`, without the sign-ins of the Code tab.

This takes Docker 28 or newer. `docker version` shows which one you have. With an older one, set `CODE_OFFLINE_MODE=nat` in `.env`; an agent can then still reach the ports of this computer, and AI Studio's among them. If you change it later, stop the agents and run `docker compose down` once.

## Folders

A project is in `CODE_DIR/reverse/<project>`:

| | |
|---|---|
| `targets/` | The files to look into, `/targets` for the agent. It can't change them. You can also copy files and whole folders there, and give them to user 1000 or let everyone read them |
| `work/` | Where the agent works: `findings.md`, and what it makes. `AGENTS.md` tells it how to go about it, and you can change that |
| `analysis/` | What Ghidra knows about each program, with the names that the agent gave. It is there again after a restart |

Deleting a project deletes all of this.

## Memory and time

Ghidra needs the processor and no GPU. It takes up to `REVERSE_GHIDRA_MEMORY` (2 GB) for each agent that uses it. That is enough for most programs; 50 MB and more may need 4 or 8 GB. The first look into a program takes from a minute to very long, `REVERSE_GHIDRA_MINUTES` at most. After that, it is fast.

The image for the agents takes several GB, and its first build downloads Ghidra (570 MB) and Java.

## Two containers

- `reverse` has the projects and this API. It runs nothing, and serves what an agent made only as a download.
- `reverse-agent` only builds the image for the agents. The Code service starts them: [what they can and can't reach](../code/README.md#what-an-agent-can-and-cant-reach).

## API

```bash
S=http://localhost:8080/api/reverse

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "My app", "question": "What does it store, and where?", "agent": {"cli": "claude", "provider": "local", "auto_approve": true}, "start": false}'
curl $S/projects/my-app/targets -F files=@app.exe -F files=@helper.dll
curl -X POST http://localhost:8080/api/code/instances/<agent>/start
curl $S/projects/my-app/findings
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/projects` | All projects · a new one: `name`, `question`, `agent` (as for `POST /api/code/instances`; `offline` is on unless it signs in by itself), and `start`: `false` leaves the agent waiting until there are files |
| GET / PATCH / DELETE | `/api/projects/{id}` | One, with its `targets` and the agent's `files` · change its `name` · delete it with everything in it, and its agent |
| POST | `…/agent` | Another agent. To write to it, use the Code service with the ID in the project's `agent` |
| POST / DELETE | `…/targets` · `…/targets/{path}` | Add `files` to look into, up to 20 at once with 500 MB each · remove one |
| GET | `…/findings` | What was found out, as Markdown |
| GET | `…/files/{path}` | Download a file that the agent made |

## Development

```bash
uv run pytest                 # with a stand-in for the Code service
GATEWAY_URL=http://127.0.0.1:8090 uv run reverse-studio serve --port 8111
```

Layout: `src/reverse_studio/` contains `studio.py` (what happens to a project), `store.py` (the projects and their folders), `files.py` (reading what an agent wrote without following its links), `gateway.py` (the way to the Code service) and `app.py` (FastAPI). `guide.md` becomes `AGENTS.md` in a new project. `agent/` is what Claude Code reads in the agents' image: that there is REA, and which of its tools are off. The rest of that image is in [services/code/agent](../code/agent/Dockerfile), and the settings for REA are in the Code service's [rea.py](../code/src/code_studio/rea.py).

To see whether REA finds Ghidra, choose **Shell** as the agent and run `rea doctor --provider ghidra`. For a new version, change `REA_VERSION` or Ghidra's address and checksum in that Dockerfile, and look at REA's release notes for the Ghidra it wants, and for new tools that run programs.
