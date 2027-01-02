# n8n

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/n8n/…`, and `http://<host>:8080/docs` documents them all.

Workflows that do things by themselves, in [n8n](https://n8n.io): on a schedule, when a message comes in, or when another program calls. You build them by hand, tell a language model what should happen, or let other programs build and run them. n8n has a node in which everything AI Studio can do is a step.

1. **Say what should happen** on the left: "Every morning at 7, read the headlines of a news feed, let AI Studio write a summary, and add it to the page News in my notebook". With the paper clip, you can add up to eight files to go by.
2. **Watch it appear** in n8n on the right. The model finds the nodes, joins them, runs the workflow and corrects what went wrong. Work also goes on when you close the page.
3. **Change it**, by hand or with another request. The model begins with the workflow as it is, so it knows what you did.
4. **Add keys and accounts yourself**, with **Credentials** above n8n. Models only see what they are called.
5. **Switch it on** in n8n with **Publish**, or ask the model to. After a change, a workflow that is on goes on with the old version until it is published again.

**Take it back** under an answer makes the workflow what it was before that request. What was changed since then goes, too; n8n has it in the workflow's history.

**Set a password for AI Studio first** (the settings button at the top right). Whoever can open n8n can run programs in its container.

## The AI Studio node

Add it like any other node: search for "AI Studio". It needs no credential. Its requests are jobs, so they take turns on the GPU with everything else, and you see them behind the jobs button.

| Operation | Uses |
|---|---|
| Chat, also about pictures | Qwen Chat |
| Make and edit pictures | Qwen Image |
| Speak, transcribe | Chatterbox or Qwen TTS |
| Make a sound, make music | Stable Audio 3, ACE Step |
| Make a video, also from a picture | Framepack |
| Search, read and write pages | Notebook, except for [private pages](../notebook/README.md#private-pages) |
| Send any request | Every tool, with the addresses in `/docs`. Work that takes a while is waited for, and comes back as files |

Files are in the items' binary fields, as for n8n's other nodes. An AI Agent can use the node as a tool.

For n8n's own AI nodes, such as AI Agent, there is a credential called **AI Studio**: choose OpenAI Chat Model, that credential, type `qwen` as the model's ID, and turn off "Use Responses API".

## For other programs and AI services

There are three ways in. All of them need AI Studio's password, if there is one: `Authorization: Bearer <password>`.

### MCP

`http://<host>:8080/api/n8n/mcp` speaks the Model Context Protocol (streamable HTTP). An AI that knows MCP gets tools with which it finds nodes, and builds, runs and publishes workflows, as the model in the tab does:

```bash
claude mcp add --transport http n8n http://<host>:8080/api/n8n/mcp --header "Authorization: Bearer the-password"
```

Other clients want it in a file like this:

```json
{"mcpServers": {"n8n": {"type": "http", "url": "http://<host>:8080/api/n8n/mcp", "headers": {"Authorization": "Bearer the-password"}}}}
```

An AI service on the internet has to be able to reach the address, with a certificate that it trusts: put a reverse proxy in front, and set a good password. Whoever has it can use all of AI Studio.

### REST

```bash
S=http://localhost:8080/api/n8n
J='Content-Type: application/json'

curl $S/workflows -H "$J" -d '{"name": "News"}'                                     # {"id": "h3Kx…", …}

# Say what it should do, and let a model build it …
curl $S/workflows/<id>/ask -F prompt="Read the feed at https://example.com/rss and let AI Studio summarize it"
curl $S/workflows/<id>/chat                                                         # until run.state is idle

# … or build it yourself
curl "$S/nodes?q=rss"
curl $S/nodes/n8n-nodes-base.rssFeedRead
curl $S/workflows/<id>/edit -H "$J" -d '{
  "put": [{"name": "Begin", "type": "n8n-nodes-base.manualTrigger"},
          {"name": "Feed", "type": "n8n-nodes-base.rssFeedRead", "parameters": {"url": "https://example.com/rss"}}],
  "connect": [{"from": "Begin", "to": "Feed"}]}'

curl $S/workflows/<id>/run -H "$J" -d '{}'                                          # what came out of every node
curl $S/workflows/<id>/publish -H "$J" -d '{"on": true}'
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/workflows` | All workflows · a new one: `name`, and maybe `nodes` and `connections` as n8n exports them, and `chat` (`provider`, `model`, `effort`, `sees`, `steps`) |
| GET / PATCH / DELETE | `/api/workflows/{id}` | One with its nodes · change `name`, `nodes` and `connections`, `settings` or `chat` · archive it |
| POST | `…/edit` | Change single nodes: `put`, `connect`, `disconnect`, `delete`. `notes` in the answer says what is still wrong or missing |
| POST | `…/publish` | Switch it `on` or off |
| POST | `…/run` | Run it once: `trigger` and `input`, if it needs them, and `wait`, in seconds |
| GET | `/api/runs` · `/api/runs/{id}` | The latest runs, also of one `workflow` · what came out of every node |
| POST | `/api/runs/{id}/stop` | Stop a run |
| GET | `/api/nodes?q=` · `/api/nodes/{type}` | Find nodes · what can be set in one |
| GET | `/api/credentials` | What the credentials are called. Never what is in them |
| POST / GET | `…/ask` · `…/chat` | Ask the model: `prompt` and `files` · what was asked for and done |
| POST | `…/stop` · `…/undo/{undo}` | Stop the model · take back what a request changed |
| DELETE | `…/chat` | Forget what was said. The workflow stays |
| POST | `/api/mcp` | The Model Context Protocol |

### n8n's own API and webhooks

n8n's [public API](https://docs.n8n.io/api/) is at `http://<host>:7863/api/v1/…`. It needs no key of its own here, only AI Studio's password:

```bash
curl http://<host>:7863/api/v1/executions -H 'Authorization: Bearer the-password'
```

Webhooks, forms and chats of your workflows are at `http://<host>:7863/webhook/…`, and need the password, too. Services on the internet that can't send one have to come through a proxy that adds it.

## What workflows can do

n8n runs as root in a container of its own, `n8n-server`, with everything allowed that n8n usually leaves out or restricts: **Execute Command**, **Read/Write Files from Disk** anywhere, **Local File Trigger**, all modules in **Code**, the environment, and community nodes. You are its owner, without signing in. Git, Python, curl and jq are there; `apt-get update && apt-get install …` in Execute Command adds more. What is installed that way is gone when the container is made anew, such as by an update: put what should stay into [server/Dockerfile](server/Dockerfile).

- **Of this machine**, workflows see two folders: `CONFIG_DIR/n8n/home` and, as `/data/outputs`, `OUTPUTS_DIR/n8n`. What they write there shows up behind the file button.
- **On the network**, they reach the internet, your local network, this machine as `host.docker.internal`, and AI Studio at `http://gateway:8090`, where no password is asked for. So a workflow can do with the tools what you can do, except for opening private pages in the notebook. They don't reach Docker's socket.
- **A model that builds workflows can run them**, with all of this. Look at what it built before you publish something that reads messages or pages from strangers: what they write can talk a model into things.

Keep passwords and keys in n8n's credentials. What is in a node's parameters, or comes out of a run, is read by the model that works on the workflow, and with Anthropic or OpenRouter it is sent there.

## Models

The button below the conversation chooses who builds. Each workflow has its own choice.

- **Qwen Chat** is on this machine, free and private. It uses the model of the Chat tab, or any other you choose. It has to be able to use tools. Large workflows are hard for it: ask for one part at a time.
- **Anthropic** and **OpenRouter** use your key from AI Studio's settings, and bill you.

## Settings and files

| Setting | |
|---|---|
| `N8N_WEB_PORT`, `N8N_WEB_HTTPS_PORT` | The ports of n8n's web UI: 7863, and 8449 for https |
| `N8N_WEB_URL` | Where browsers find it behind a reverse proxy. Without it, n8n shows the address with which it was last opened in its webhooks. Credentials that sign in with another service (OAuth) often want a fixed address with https |
| `N8N_TIMEZONE` | For schedules, e.g. `Europe/Berlin` |

Back up `CONFIG_DIR/n8n`: `home` has n8n's database with the workflows, and the key that its credentials are encrypted with, and `chats` has the conversations.

With https, the browser asks about the certificate of `N8N_WEB_HTTPS_PORT` separately. If n8n stays empty, open it once in a tab of its own (the button at its top), and accept the certificate there.

n8n is free for your own and your company's internal use, under its [Sustainable Use License](https://docs.n8n.io/sustainable-use-license/).

## Development

```bash
uv run pytest                 # with stand-ins for n8n and the models

docker build -t n8n-server server && docker run -p 5678:5678 n8n-server
N8N_SERVER_URL=http://127.0.0.1:5678 GATEWAY_URL=http://127.0.0.1:8090 uv run n8n-studio serve --port 8114
```

Layout: `src/n8n_studio/` contains `n8n.py` (n8n's API), `catalog.py` (its nodes, in few words for a model), `flow.py` (changes to a workflow, and what came out of a run), `tools.py` (the tools, for the model here and for MCP), `work.py` (the model's instructions), `mcp.py` and `app.py` (FastAPI). The conversation itself is in [services/common](../common/README.md). `server/` has the image of n8n: `start.js` and `hooks.js` sign in, `page.js` says which workflow is open, and `nodes/AiStudio.node.js` is the node.

**A new version of n8n**, now 2.49.9: change the version and digest in [server/Dockerfile](server/Dockerfile), and take a Node with the same first number as in n8n's image. Then check whether what `hooks.js` and `n8n.py` use is still there: both use the API of n8n's web UI, which can change without notice.

After a change of the API: `uv run python -c "import json; from n8n_studio.app import create_app; from n8n_studio.config import Settings; print(json.dumps(create_app(Settings()).openapi(), indent=1))" > openapi.json`
