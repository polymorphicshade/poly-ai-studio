# Draw

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/draw/…`, and `http://<host>:8080/docs` documents them all.

Diagrams, wireframes and sketches in [ExcaliDash](https://github.com/ZimengXiong/ExcaliDash), a home for [Excalidraw](https://excalidraw.com) drawings. You draw by hand, or tell a language model what you want, and both of you work in the same drawing.

1. **Open a drawing**, or make a new one. ExcaliDash is on the left, as it is anywhere else: collections, trash, history, libraries, export.
2. **Say what you want** on the right: "Three screens for a shopping app: a list, a product and the basket", "Turn this into a flowchart", "Line these up and give each team a colour". With the paper clip, or by dropping them there, you can add up to eight files to go by: a sketch, a screenshot, a PDF, a list.
3. **Watch it appear.** The model draws while you look, and then looks at the result itself to correct it. You can go on drawing meanwhile. Work also goes on when you close the page.
4. **Change it**, by hand or with another request. The model begins with the drawing as it is, so it knows what you did.

**Take it back** under an answer brings the drawing back to what it was before that request. What was drawn since then goes, too; ExcaliDash has it in the drawing's history.

What the model draws are ordinary elements: text belongs to its box, arrows stay joined to the shapes when you move them, and each screen is a frame that you can move or export by itself. It leaves alone what it doesn't know, such as pictures and freehand lines.

## Models

The button at the top of the conversation chooses who draws. Each drawing has its own choice.

- **Qwen Chat** is on this machine, free and private. It uses the model of the Chat tab, or any other you choose. It has to be able to use tools; turn off "It can see pictures" if it only knows text. Ask for one screen or one diagram at a time, and start simple. `CHAT_CONTEXT` limits how much it can do in one request; when it is full, what was drawn is kept, and "go on" continues.
- **Anthropic** and **OpenRouter** use your key from AI Studio's settings, and bill you. The requests, the drawing, pictures of it and your files are sent there.

## Three containers

| | |
|---|---|
| `draw` | This service: the model's tools, the conversations, and the pictures that models look at |
| `draw-backend` | ExcaliDash's server, which keeps the drawings |
| `draw-web` | ExcaliDash's web UI, on a port of its own: `DRAW_WEB_PORT`, and `DRAW_WEB_HTTPS_PORT` for https |

The drawings are in `CONFIG_DIR/draw/excalidash`, a SQLite database, and the conversations in `CONFIG_DIR/draw/chats`. Back up both.

ExcaliDash's own users and sign-in are off: AI Studio's password protects it, as everything else. Its AI features are off, too.

With https, the browser asks about the certificate of `DRAW_WEB_HTTPS_PORT` separately. If the drawing stays empty, open it once in a tab of its own (the button at its top), and accept the certificate there.

## API

```bash
S=http://localhost:8080/api/draw

curl $S/drawings -H 'Content-Type: application/json' -d '{"name": "Shop", "settings": {"provider": "local"}}'
curl $S/drawings/<id>/run -F prompt="Three screens for a shopping app" -F files=@notes.md
curl $S/drawings/<id>                                            # until run.state is idle
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/drawings` | All drawings · a new one: `name`, `settings` (`provider`, `model`, `effort`, `sees`, `steps`) |
| GET / PATCH / DELETE | `/api/drawings/{id}` | What was asked for and done · change `name` or some `settings` · put it into the trash |
| POST | `…/run` | Ask for something: `prompt` and `files` |
| POST | `…/stop` | Stop. What was drawn so far stays |
| POST | `…/undo/{undo}` | Take back what a request changed: `undo` of its answer in `chat` |
| DELETE | `…/chat` | Forget what was said. The drawing stays |

The drawings themselves come from ExcaliDash's own API, at its port under `/api`.

## Development

```bash
uv run pytest                 # with stand-ins for ExcaliDash and the models

docker build -t excalidash-backend backend && docker run -p 8001:8000 excalidash-backend
DRAW_EXCALIDASH_URL=http://127.0.0.1:8001 GATEWAY_URL=http://127.0.0.1:8090 uv run draw-studio serve --port 8112
```

Layout: `src/draw_studio/` contains `work.py` (the model's instructions and tools), `scene.py` (drawings in few words for a model, and back into Excalidraw's elements), `order.py` (what lies above what), `lettering.py` (how much room text takes), `picture.py` (what the model sees), `excalidash.py` (its API) and `app.py` (FastAPI). The conversation itself is in [services/common](../common/README.md). `backend/` and `web/` have the images of ExcaliDash: both need the same version. With a new one, check whether its API and `ELEMENT` in `work.py` still fit.

After a change of the API: `uv run python -c "import json; from draw_studio.app import create_app; from draw_studio.config import Settings; print(json.dumps(create_app(Settings()).openapi(), indent=1))" > openapi.json`
