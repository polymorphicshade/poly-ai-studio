# Pixel Art

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/pixel-art/…`, and `http://<host>:8080/docs` documents them all.

Sprites, animations and tiles for games, with [SpriteKiln](https://github.com/brunocpf/spritekiln): over 40 tools that run image and video models and snap the result to a true pixel grid, a small palette and a clean cutout. You use them on SpriteKiln's own page, or tell a language model what you want, and it uses the same ones.

1. **Say what you want** on the left: "A knight, a wizard and an archer as 48×48 sprites in the same style", "Make this one swing its sword", "Give it a red cape, and turn it to face 4 directions". You can add up to eight files, such as a sprite of your own.
2. **Or use the tools yourself** on the right. Each has a form that says what it needs. The results collect under History, with the sheet, the GIF, an animated PNG and a description of the frames that Aseprite can read.
3. **Do both.** The history is one for everybody: what the model makes appears there (marked ✦), and what you make, it can use. It knows which tool you have open and which sprite is selected, so "this one" is enough. It can also fill in a tool's form for you to finish.

The coding agents of the [Godot tab](../godot/README.md#pixel-art) can order sprites here for their games. Each order is a project, which you can open and go on with.

Every run has a number, and every result a name such as 12.1. Both of you can use these names. Work goes on when you close the page.

## Which tool

| | |
|---|---|
| 01 | A sprite from a description, at the size you say |
| 04, 05, 06 | Change a sprite, change a part of it, turn it |
| 10, 10b | Animate any sprite; a walk from the side |
| **10t** | Animate a sprite with a transparent background, with Wan-Alpha. The background is never drawn, so nothing has to be cut out: best for soft edges, glow, smoke and hair |
| 09, 09b | A sheet with a character walking in 4 directions |
| 12, 13, 30b | Textures and tilesets |
| 14, 15, 21, 28 | Repair, slice, recolour, normal map. They need no model and take seconds |
| 22 to 27 | Smooth 2D art, not pixel art |

10t isn't one of SpriteKiln's own. AI Studio's [Wan](../wan/README.md) service makes the movement with [Wan-Alpha](https://github.com/WeChatCV/Wan-Alpha), and SpriteKiln's nodes turn it into a sprite animation in the colours of your sprite. For transparent videos that aren't pixel art, use Wan's own tab.

## Models and memory

The models download when a tool first needs them; its form says how much that is: 21 GB for text to sprite, 31 GB for animations, less when they share some. 01c, 01d, 18b and 18c need a LoRA that only people with an account at Civitai can download. The form links to it. Add the file under **Models** (the file button at the top right), to the LoRAs of Pixel Art, under exactly the name that the form says.

- The service has a ComfyUI of its own, which only runs while something is made and up to `PIXEL_ART_IDLE_MINUTES` after that. It starts in up to a minute, and ends when another tool needs the GPU.
- It is set up for 24 GB on the GPU and 16 GB of RAM: models go from the disk straight to the GPU and aren't kept in RAM, and two large text encoders are smaller versions of SpriteKiln's. With 64 GB of RAM or more, `PIXEL_ART_KEEP_IN_RAM=1` makes one run after the other faster.
- When the chat uses Qwen Chat, the two take turns on the GPU. So the model asks for several sprites at once where it can.
- Licenses: most of the models may be used for anything, but not all, for example not RD Flow of tool 29. 18b and 18c ask for a credit when you publish the results. If you ever want to sell what you make, look at the license table in [SpriteKiln's README](https://github.com/brunocpf/spritekiln#readme) first. SpriteKiln itself is under the GPL v3.

The button at the bottom of the conversation chooses who uses the tools: Qwen Chat, or one of Anthropic's or OpenRouter's models with your key from AI Studio's settings. It has to be able to use tools. If it can see pictures, it looks at every result and corrects it.

With https, the browser asks about the certificate of `PIXEL_ART_WEB_HTTPS_PORT` separately. If the page stays empty, open it once in a tab of its own (the button at its top), and accept the certificate there.

## API

```bash
S=http://localhost:8080/api/pixel-art

curl $S/tools/01                                                 # its settings
curl $S/tools/01/run -F settings='{"subject": "a red potion", "art_width": 32, "art_height": 32}'
curl $S/runs/<id>                                                # until status is done; images has the results
curl $S/tools/10/run -F pictures=@hero.png                       # or -F settings='{"2.image": "12.1"}'

curl $S/projects -H 'Content-Type: application/json' -d '{"name": "Dungeon"}'
curl $S/projects/<id>/run -F prompt="Six potions in different colours, 32x32"
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/tools`, `/api/tools/{tool}` | What there is · a tool with its settings |
| POST | `/api/tools/{tool}/run` | Run it: `settings` (JSON), `pictures`, `seed`, `fps` |
| GET / DELETE | `/api/runs`, `/api/runs/{run}` | What was made, by anybody · take it out of the history; the files stay |
| POST | `/api/runs/{run}/cancel` | Stop it |
| GET | `/api/runs/{run}/sprites/{number}`, `…/files/{name}` | A result as a PNG, pixel for pixel · everything that was saved |
| POST | `/api/show` | Show a `picture` such as 12.1 on SpriteKiln's page, wherever it is open |
| GET / POST | `/api/projects` | All conversations · a new one: `name`, `settings` (`provider`, `model`, `effort`, `sees`, `steps`) |
| GET / PATCH / DELETE | `/api/projects/{id}` | What was asked for and done · change it · delete it |
| POST | `…/run`, `…/stop` | Ask for something: `prompt` and `files` · stop |
| DELETE | `…/chat` | Forget what was said |

Finished files are in `OUTPUTS_DIR/pixel-art`. `CONFIG_DIR/pixel-art` has the conversations, the history (`runs.json`), and the pictures that the tools were given (`input`).

## Development

```bash
uv run pytest                 # with stand-ins for SpriteKiln, ComfyUI, Wan and the models
```

Layout: `src/pixel_art/` contains `tools.py` (what SpriteKiln's workflows can do, and the workflow that comes of some settings), `models.py` (downloads), `comfy.py` (ComfyUI's process and its turn on the GPU), `queue.py` (the runs), `alpha.py` (tool 10t), `sprites.py` and `pictures.py` (results, their names, and what a model sees of them), `page.py` (SpriteKiln's page and what it asks), `work.py` (the model's instructions and tools) and `app.py` (FastAPI). `web/studio.js` is added to SpriteKiln's page. The conversation itself is in [services/common](../common/README.md).

The Dockerfile names the exact versions of ComfyUI, SpriteKiln and the node packs. It starts ComfyUI once and ends if one of SpriteKiln's nodes is missing. With a new version of SpriteKiln, compare `tools.py` with `buildModel` in its `webui/app.js`, `sprites.py` with `itemsOf` in `viewer.js`, and see whether the functions that `web/studio.js` replaces are still there.

After a change of the API, with ComfyUI's folder from the image (`docker cp`) in `PIXEL_ART_COMFYUI_DIR`: `uv run python -c "import json; from pixel_art.app import create_app; from pixel_art.config import Settings; print(json.dumps(create_app(Settings.from_env()).openapi(), indent=1, ensure_ascii=False))" > openapi.json`
