# Qwen Chat

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/qwen-chat/…`, and `http://<host>:8080/docs` documents them all. `/v1/…`, the API for programs made for OpenAI or Anthropic, keeps its path. Settings are explained in [.env.example](../../.env.example).

A chat and its API for [Qwen4-35B-A3B](https://huggingface.co/Qwen/Qwen4-35B-A3B) and similar models, on one NVIDIA GPU.

- Chat history with search and export. A reply keeps being written if you close the page.
- Images, videos, PDFs, code and other text files: attach them, paste them or drop them on the page.
- Tools: the model searches the web (through your own SearXNG), reads web pages, calculates, and uses the rest of AI Studio, such as the notebook, when it needs to.
- Edit a message or regenerate a reply and go on from there. The old versions stay.
- Saved instructions, such as a role or a style of answer, for single chats or all new ones.
- Formulas and colored code.
- Long chats go on: when the context fills up, the model gets a summary of the oldest messages.
- Adjustable thinking (off, low, high, extra high), with the model's thoughts shown on request.
- Any GGUF or safetensors model that llama.cpp supports, from Hugging Face or from your own disk, set in one line. Each chat can have another one.
- Loads the model with the first message. A button and an API call unload it, so other apps can use the GPU.
- APIs for other programs: OpenAI-compatible, and Anthropic-compatible for Claude Code.

The model runs in [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`, which the app starts and stops by itself.

## Choosing a model

Set `CHAT_MODEL` in `.env`, then run `docker compose up -d`:

| Value | Meaning |
|---|---|
| `unsloth/Qwen4-35B-A3B-GGUF:UD-IQ4_XS` | A Hugging Face repo, and which quant of it (this is the default) |
| `https://huggingface.co/owner/name/blob/main/model-Q4_K_M.gguf` | The page of a file. The page of a repo or a folder works too |
| `my-model.gguf` | Your own file in `CHAT_MODELS_DIR` (`./data/models/my-chat-models` by default) |
| `my-model` or `my-model:Q4_K_M` | Your own folder in `CHAT_MODELS_DIR`, with GGUF or safetensors files |

For a split model, any one of its parts will do. The vision part (`mmproj-*.gguf`) is found by itself if it is in the same repo or folder; without it, the model only reads text. Private and gated models need `HF_TOKEN`.

**Safetensors models** are converted to GGUF on first use, because llama.cpp can't load them directly. The result (`CHAT_QUANTIZE`, `Q4_K_M` by default) is kept, so this happens once. It is slow and needs a lot of disk space: about 1.5 times the size of a 16-bit model, on top of the original. If a GGUF version exists, use that instead.

**Another model for a chat.** Chats use `CHAT_MODEL` unless you choose another model under the message box: one that is on the disk, or any other from Hugging Face by its name, in the forms above. It is kept with the chat and answers from the next reply on. New chats begin with the one you chose last.

- Only one model is loaded at a time, so going back and forth between chats with different models takes a moment each time.
- A model that isn't on the disk yet is downloaded with the first message, which can take a long time.
- The context size and the other settings in `.env` count for every model, and so do the sampling settings, which are Qwen's.
- Pictures, videos, tools and thinking only work with models that can handle them.
- In the API, it is the `model` of a chat: `POST /api/chats` and `PATCH /api/chats/{id}`.

**Another model for one request.** `POST /v1/chat/completions` and `POST /v1/messages` take `use_model`, with the same values as above (your own files only from `CHAT_MODELS_DIR`). It loads in place of the running model once that has finished its replies, and the next request without it brings the configured one back. `GET /api/models` lists what is on the disk. This is how characters, assistants, 3D projects and coding agents can have a model of their own.

**Choosing a model in other programs.** `GET /v1/models` lists the configured model first, then all others that are on the disk. A program that sends one of these names as `model` gets that model, which is loaded in the same way. Any other name, such as `gpt-4`, gets the configured one. If a program uses several models by turns, for example a second one for chat titles, set them all to the same: each change loads a model again.

### Uncensored Qwen4
```ini
CHAT_MODEL=bartowski/kitaniai_Qwen4-35B-A3B-Uncensored-GGUF:IQ4_XS
```

### Which quant for which card

| GPU | Suggested | What to expect |
|---|---|---|
| 24 GB (RTX 3090, 4090) | `UD-IQ4_XS` (default) | All of it fits on the GPU |
| 16 GB (RTX 4070 Ti Super, 4080) with 32 GB of RAM | `UD-IQ4_XS` (default) | The experts stay in RAM and the GPU caches the busiest ones |
| 16 GB with less RAM | `UD-IQ2_XXS` | Small enough for the GPU alone, but less precise. With a larger one, the part that doesn't fit is in RAM and computed by the CPU, which is slower |

llama.cpp measures the free GPU memory each time it loads the model and arranges the model to match, so there is nothing to set per card. Another app that is using the GPU at that moment leaves less room and makes the model slower. AI Studio unloads its other tools first, so this only concerns programs outside it.

The app also turns on the model's built-in draft head (MTP), which speeds up writing, and 8-bit context memory. Qwen4's 11.5 GB lookup table is read from disk as needed, so keep `MODELS_DIR` on an SSD.

### RAM

When the default model doesn't fit on the GPU, llama.cpp's cache for experts needs all of them in RAM: 17 GB. The app only uses it if they fit there with 4 GB to spare. Otherwise only the part that the GPU has no room for is in RAM, which writes slower but doesn't bring the computer to a halt. The log says how much that is about: `The model takes … MiB, about … of it in RAM`. A request with `leave_gb` that would need more RAM than there is gets an error.

llama.cpp keeps what it has read in RAM, so that it can go back to another chat without reading it again. By itself it uses up to 8 GB for that, which long chats fill. Next to a model that is partly in RAM, that can be more than the computer has, and it slows down to a crawl. So the app allows an eighth of the RAM that is free when the model loads, between 1 and 8 GB. To set it yourself, use `CHAT_ENGINE_ARGS=--cache-ram 4096` (in MiB; 0 turns it off). Less makes it slower to go back and forth between chats, or between the characters in a chat.

### Why llama.cpp

| Engine | On a single 16 or 24 GB card |
|---|---|
| **llama.cpp** | Runs on both, fully or partly on the GPU. Loads any GGUF file, and handles images and video. |
| vLLM | Best with many users at once and several GPUs. The [RTX 3090 comparison](https://doug.sh/posts/qwen4-vllm-llamacpp-rtx-3090/) used two cards, and recommends llama.cpp for one. |
| [Basalt](https://github.com/jesdga95/basalt) | Very fast, but only runs on NVIDIA's Blackwell chips (RTX 50 series). |
| [Strata](https://github.com/Niko1221/Strata) | Often faster than llama.cpp when the model doesn't fit on the card, but only for the model families it supports. |

Published speeds for this model with llama.cpp, not measured with this app:

- **RTX 3090:** [about 155 (prose) to 208 (code) tokens per second](https://github.com/feveromo/qwen4-3090) with tuned settings and the draft head, and [110 without it](https://github.com/lifeidle/qwen4-35b-a3b-benchmarks).
- **16 GB card:** [127 tokens per second](https://unsloth.ai/docs/models/qwen4) with the expert cache and 70 without. The source doesn't name the card.

## Web search

The model searches through a [SearXNG](https://docs.searxng.org/) server that you run. Set its address in the chat's settings, or as `CHAT_SEARXNG_URL` in `.env`. The one in the chat's settings wins. If it runs on the same machine as AI Studio, its address is `http://host.docker.internal:8888`, not `localhost`.

SearXNG only answers programs if its `settings.yml` allows JSON:

```yaml
search:
  formats:
    - html
    - json
```

If you don't have one yet, this runs it on port 8888. Add the lines above to `./searxng/settings.yml` after the first start, then restart it:

```bash
docker run -d --name searxng --restart unless-stopped -p 8888:8080 -v ./searxng:/etc/searxng searxng/searxng
```

**Test** in the chat's settings tells you what is wrong if it doesn't work. Without SearXNG, the model can still read pages you give it the address of, and calculate. The **Tools** box under the message turns all of it off.

The app only reads public web pages, never addresses on your own network. Still, a web page can contain text that tries to steer the model, so check what it says about pages you don't trust.

## AI Studio as a tool

With **Tools** on, the model can also use AI Studio, here, in the Assistant tab, and as a character that is an agent:

- **Notebook.** It searches your pages, reads them, and writes in them when you ask for it. Each time it writes is a version in the notebook's history, which you can undo. It doesn't see [private pages](../notebook/README.md#private-pages).
- **Pictures.** "Make a picture of that" starts one in Qwen Image.
- **Everything else.** It looks up what the other tabs can do in their API descriptions, and uses that: speech, music, videos, 3D projects, drawings, characters, the files that were made and the jobs that run. For this it needs several steps, and a small model can get them wrong.

Work that needs another model becomes a job. Below the reply you see how it is going, and then the picture, the sound or the video. In this tab, it begins when the reply is finished. An assistant or a character asks the chat model again after each step, so there the reply comes after the work, and the chat model has to load again in between.

It can't delete anything, change settings, write in other chats, open the notebook's private pages, build or run n8n's workflows, use the browser of the Browser tab, or use the coding agents and their terminals. Nor can it look at a picture that was made: for that, attach it to a message.

**What it reads can get out.** The model can read your notes, your files and other chats, and it also opens web pages. Text on a page can try to make it put something private into the address of another page. If that must never happen, turn off **AI Studio as a tool** in the chat's settings, which counts for all three tabs, or **Tools** for that chat.

The tools come from the gateway (`GATEWAY_URL`, which `docker-compose.yml` sets). Without it, the others still work.

## Claude Code

[Claude Code](https://code.claude.com/docs) can work with this model instead of Claude. Save this as `qwen.json`, with the address of this app:

```json
{
  "env": {
    "ANTHROPIC_BASE_URL": "http://<host>:8080",
    "ANTHROPIC_AUTH_TOKEN": "local",
    "ANTHROPIC_MODEL": "qwen",
    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "qwen",
    "ANTHROPIC_DEFAULT_SONNET_MODEL": "qwen",
    "ANTHROPIC_DEFAULT_OPUS_MODEL": "qwen",
    "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "131072",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"
  }
}
```

Then start it with `claude --settings qwen.json`. Without that option, Claude Code uses Claude as before.

- **Context:** set `CHAT_CONTEXT=131072` in `.env`, because Claude Code's instructions and the files it reads soon fill the default of 65536. `CLAUDE_CODE_MAX_CONTEXT_TOKENS` must be the same number: it tells Claude Code when to shorten the conversation. If the model gets too slow, lower both.
- **Names and token:** any model name works, and any token too, unless `AUTH` is set in `.env`: then the token is the password from it. The configured model answers, unless the name is one of those that `GET /v1/models` lists.
- **Thinking** follows `/effort`. Medium counts as high and max as extra high, because Qwen4 doesn't have those levels.
- **Web search:** Claude Code's WebSearch tool searches through your SearXNG, once that is set up as described [above](#web-search). It finds pages; to read one, Claude Code uses its own WebFetch, from the computer it runs on.
- **One at a time:** requests wait for each other, so subagents don't make it faster.
- **Network:** Claude Code's WebFetch tool still asks `api.anthropic.com` whether a site is safe. Add `"skipWebFetchPreflight": true` next to `"env"` to stop that.

Anthropic doesn't support using Claude Code with other models, so an update of it can break something. Other programs made for Anthropic's API work too, with `http://<host>:8080` as the base URL. Of the tools that Anthropic's servers run, only `web_search` works.

### Running commands without approval

Claude Code asks before it runs most commands. Its auto mode doesn't help here, because the safety check behind it isn't available with a local model. To turn approvals off, add this next to `"env"` in `qwen.json`:

```json
"permissions": {
  "defaultMode": "bypassPermissions",
  "deny": ["Bash(git push *)"]
}
```

This affects only sessions started with `qwen.json`. Claude Code shows a warning to accept the first time. `deny` rules still apply, and a few dangerous commands, such as `rm` on critical paths, still ask. For a single session, use `claude --settings qwen.json --dangerously-skip-permissions` instead.

**Use this in a container or VM.** The model can run any command as your user, and a mistake or a malicious web page can make it run a harmful one. `deny` rules match the text of a command, so they don't catch everything. Outside a container, commit your work first. That protects the project, but not your other files.

A safer choice is to approve only the tools and commands you use often. Everything else still asks:

```json
"permissions": {
  "allow": ["Edit", "Write", "WebSearch", "Bash(git status *)", "Bash(git diff *)", "Bash(npm test *)"]
}
```

A plain `"Bash"` in that list allows every command.

## Documents and long chats

PDFs and text files are turned into text when you upload them, and the whole text goes to the model. A document that takes more than 70% of the context is refused. Scanned pages go to the model as pictures, which needs the model's vision part.

When a chat gets close to `CHAT_CONTEXT`, the model writes a summary of the oldest messages and continues with that instead. A line in the chat shows where, and you can read the summary. The chat itself keeps every message.

If the model runs out of GPU memory, for example on a large image, keep more of it free with `CHAT_ENGINE_ARGS=--fit-target 2048` (in MiB; the default is 1024).

## API

| | |
|---|---|
| `POST /v1/chat/completions` | OpenAI-compatible, for other programs. Nothing is saved |
| `POST /v1/messages`, `/v1/messages/count_tokens` | Anthropic-compatible, for [Claude Code](#claude-code) and others. Nothing is saved |
| `GET /v1/models` | The configured model and the others on the disk, for both |
| `GET /api/chats`, `POST /api/chats` | List the chats or search them (`?q=`), start one |
| `GET`, `PATCH`, `DELETE /api/chats/{id}` | Read a chat, rename it or change its instructions, delete it |
| `POST /api/chats/{id}/messages` | Send a message and get the reply, streamed or (`"stream": false`) in one piece. `edit_of` replaces an earlier message |
| `POST /api/chats/{id}/regenerate`, `/stop` | Write the last reply again, or cut it short |
| `POST /api/chats/{id}/version` | Go to another version of a message |
| `GET /api/chats/{id}/export`, `/api/export` | Download a chat as Markdown or JSON (`?format=json`), or all of them as a zip |
| `GET /api/chats/{id}/stream` | Follow a reply that is being written |
| `POST /api/files` | Upload an image, a video or a document to attach to a message |
| `GET /api/files/{id}/parts` | The same upload as `content` for `/v1/chat/completions`, for programs that have chats of their own. `POST /api/files/{id}/keep` stops it from being deleted after a day, and `DELETE /api/files/{id}` deletes it |
| `GET`, `POST /api/presets`, `PUT`, `DELETE /api/presets/{id}` | The saved instructions |
| `GET`, `PATCH /api/settings`, `POST /api/settings/test-search` | The SearXNG address, and a test of it. `studio_tools` turns AI Studio as a tool on and off |
| `GET /api/tools`, `POST /api/tools/{name}` | The tools, for other programs that offer them to the model through `/v1/chat/completions`, and to run one. This is how assistants and Character's agents use them |
| `GET /api/health` | What the model is doing: download progress, loaded or not, in use or not |
| `POST /api/load` | Load the model now |
| `POST /api/unload` | Free the GPU memory. Answers 409 while a reply is being written; `?wait=true` waits for it instead |

```bash
curl http://localhost:8080/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"messages": [{"role": "user", "content": "Why is the sky blue?"}], "reasoning_effort": "low"}'

curl -X POST http://localhost:8080/api/qwen-chat/unload
```

## Development

```bash
uv run pytest       # no GPU, model or network needed
```

Without `llama-server` on the PATH (or in `CHAT_LLAMA_DIR`), `uv run qwen-chat serve` uses a mock engine with canned answers, to try the API without a GPU.

The llama.cpp version is pinned in the `Dockerfile` (`LLAMA_IMAGE`). It must be b13435 or newer, for `--moe-cache-fit`.
