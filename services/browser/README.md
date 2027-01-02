# Browser

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/browser/…`, and `http://<host>:8080/docs` documents them all.

A browser that runs on this machine and that you use in AI Studio, next to a language model that can use it, too. It is [Helium](https://helium.computer): Chromium with uBlock Origin built in. Chromium itself and Chrome no longer run the full uBlock Origin.

1. **Open AI Studio over https**: `https://<host>:8443`. Browsers only show this kind of video there, or on `localhost`. The tab has a link.
2. **Press Open the browser**, and use the browser like any other, with sound and the clipboard.
3. **Say what you want to know or do** on the left: "Find three quiet dishwashers under 600 euros and compare them", "Download the manual from this page". The model begins with the page that is open. You can watch, and work in the browser at the same time. It goes on when you close the page.
4. **Sign in yourself.** The model ends and tells you when a page wants a password, a code or proof that you are a person. Afterwards, say "go on".
5. **Get your files** behind **Files**: what you or the model downloaded is there, and in AI Studio's file manager under `browser`. For the opposite direction, **Add files for web pages** puts yours there: they are in the folder that opens when a page asks for a file.

**Close** frees the browser's memory. It also closes by itself when nobody has used it for half an hour (`BROWSER_IDLE_MINUTES`). Tabs, logins and add-ons are there again the next time.

On a phone, **Keyboard** brings up the keys. **Full screen** leaves more room for the page, where the phone allows it.

**Set a password for AI Studio first** (the settings button at the top right). Whoever can open this tab is signed in wherever you are.

## Add-ons

uBlock Origin is there from the beginning. For others, such as Bitwarden:

1. When the browser opens for the first time, Helium asks whether it may use its own services. Allow them: add-ons come from the Chrome Web Store through Helium's server, so that Google doesn't see who asks. If you said no, it is in the browser's settings.
2. Press **Add-ons**, which opens the Chrome Web Store, and install what you want.
3. Pin it with the puzzle button at the top, and sign in to it there.

Add-ons and their settings are kept in `CONFIG_DIR/browser/profile`, also when the container is made anew. Models can't see add-ons, their windows or the browser's settings. What an add-on fills into a page is part of that page: see below.

**Your own Bitwarden server** in the local network has to be allowed: `BROWSER_LOCAL_ADDRESSES=192.168.1.20` in `.env`, then `docker compose up -d`.

## What the model can and can't do

It reads pages as text, looks at them as pictures, clicks, writes, chooses, scrolls, goes from tab to tab, and downloads and uploads the files behind **Files**. It is told to buy, send, publish or delete only what you asked for.

It can't, whatever it is told:

- read what is in fields for passwords, card numbers and one-time codes, or write into them. In its pictures, they are covered
- open the browser's own pages, add-ons or files of this machine, or run scripts in a page
- reach your local network or AI Studio, as long as `BROWSER_LOCAL_ADDRESSES` is empty. This holds for the whole browser, so for web pages and for you, too. With `all`, the model could open the router, and everything else at home that asks for no password

**It can do in a page what you can do there.** If you are signed in to your mail, it can read and send mail. Web pages are written by strangers, and some try to give orders to models that read them. The model is told not to follow them, but no model is safe from that. So sign in only to what it may use, don't leave it alone with accounts that matter, and sign out of the others. A password that a page shows as plain text is text like any other.

With Anthropic and OpenRouter, the pages that the model reads and looks at are sent there. With Qwen Chat, they stay on this machine.

Models in AI Studio's chats can't use the browser.

## Models

The button below the conversation chooses who does the work.

- **Qwen Chat** is on this machine, free and private. It uses the model of the Chat tab, or any other you choose. It has to be able to use tools. Ask for one thing at a time.
- **Anthropic** and **OpenRouter** use your key from AI Studio's settings, and bill you. They are better at long tasks, which also cost the most: every page that the model reads is paid for.

For a model that only knows text, turn **It can see pictures** off.

## For other programs and AI services

There are three ways in. All of them need AI Studio's password, if there is one: `Authorization: Bearer <password>`. They use the same browser as you, with your logins.

### MCP

`http://<host>:8080/api/browser/mcp` speaks the Model Context Protocol (streamable HTTP). An AI that knows MCP gets the tools of the model in the tab:

```bash
claude mcp add --transport http browser http://<host>:8080/api/browser/mcp --header "Authorization: Bearer the-password"
```

Other clients want it in a file like this:

```json
{"mcpServers": {"browser": {"type": "http", "url": "http://<host>:8080/api/browser/mcp", "headers": {"Authorization": "Bearer the-password"}}}}
```

### REST

```bash
S=http://localhost:8080/api/browser
J="Content-Type: application/json"

# Let the model in the tab do it …
curl $S/ask -F prompt="What is new in the latest version of Blender?"
curl $S/chat                                                                        # until run.state is idle

# … or do it yourself
curl $S/tools                                                                       # what there is, and what each one takes
curl $S/tools/open_page -H "$J" -d '{"given": {"url": "https://example.com"}}'      # the page as text
curl $S/tools/click -H "$J" -d '{"given": {"ref": "1"}}'

curl $S/files                                                                       # what was downloaded
curl -OJ $S/files/manual.pdf
```

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/state` | Whether it is open, and what is wrong, if something is |
| POST | `/api/open` · `/api/close` | Open the browser, and maybe a `url` in it · close it |
| GET | `/api/tabs` | The tabs with web pages |
| GET / POST | `/api/tools` · `/api/tools/{name}` | What can be done · do it, with what it takes in `given` |
| POST | `/api/mcp` | The Model Context Protocol |
| GET / POST | `/api/files` | The files · add one, as `file` |
| GET / DELETE | `/api/files/{name}` | Download it · delete it |
| POST / GET | `/api/ask` · `/api/chat` | Ask the model: `prompt` and `files` · what was asked for and done |
| PATCH / DELETE | `/api/chat` | Choose the model: `provider`, `model`, `effort`, `sees`, `steps` · forget what was said |
| POST | `/api/stop` | Stop the model |

## Settings and files

| Setting | |
|---|---|
| `BROWSER_IDLE_MINUTES` | Minutes without use until it is closed: 30. `0`: never |
| `BROWSER_LOCAL_ADDRESSES` | What it can reach in the local network, separated by commas. Empty: nothing. `all`: everything, and AI Studio |
| `BROWSER_MEMORY` | The most memory it can use: `4g`. The browser takes about 1 GB with a few tabs |
| `BROWSER_FPS`, `BROWSER_BITRATE` | How smooth the picture is: 30 pictures and 8000 kilobits a second |
| `BROWSER_WAYLAND` | `false` shows it through X11, if there are problems with the picture |
| `BROWSER_SANDBOX` | `0` starts it without Chromium's sandbox, see below |

`CONFIG_DIR/browser` has the conversation in `chat`, and tabs, logins and add-ons in `profile`. Whoever has a copy of `profile` can use your logins, so keep backups of it safe. Downloads are in `OUTPUTS_DIR/browser`.

The browser doesn't use the GPU. Pages and the video of them are drawn by the processor, so the models keep all of the GPU's memory.

### If it doesn't open

```bash
docker compose logs browser-chromium
```

- **Its sandbox doesn't work on this system.** Some systems, such as Ubuntu 24.04, don't let programs in containers make what the sandbox consists of. `sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0` on the host allows it until the next start; a file in `/etc/sysctl.d` keeps it. Or set `BROWSER_SANDBOX=0`: then only the container keeps a harmful web page away from the rest, and not from your logins in the browser.
- **The local network can't be closed to it.** Check `BROWSER_LOCAL_ADDRESSES`. If it is right, the host has no nftables.
- **The picture stays black.** Try `BROWSER_WAYLAND=false`.

## Development

```bash
uv run pytest                 # with stand-ins for the browser and the models
```

To work on the service with a real browser, build both images with `docker compose build browser browser-chromium`: the sockets that they share are in a volume.

Layout: `src/browser_studio/` contains `devtools.py` (the connections to the browser), `tabs.py` (what can be done in a tab), `page.js` (turns a page into text with numbers, inside the page), `tools.py` (the tools, for the model here and for MCP), `work.py` (the model's instructions), `mcp.py` and `app.py` (FastAPI). The conversation itself is in [services/common](../common/README.md). `chromium/` has the image with the browser: `entrypoint.sh` closes the local network, `control.py` starts and ends the browser, and `seccomp.json` is Docker's own list of what programs can ask of the system, with what Chromium's sandbox needs.

**A new version of the browser**, now 0.23.4.1. Browsers have to be up to date, so look for one often: [Helium's releases](https://github.com/imputnet/helium-linux/releases). Change the version and the checksum in [chromium/Dockerfile](chromium/Dockerfile), and run `docker compose up -d --build browser-chromium`. uBlock Origin updates its lists by itself.

**A new version of Selkies**, which sends the picture: change it in [Dockerfile](Dockerfile) and [chromium/Dockerfile](chromium/Dockerfile), which need the same one.

After a change of the API: `uv run python -c "import json; from browser_studio.app import create_app; from browser_studio.config import Settings; print(json.dumps(create_app(Settings()).openapi(), indent=1, ensure_ascii=False))" > openapi.json`
