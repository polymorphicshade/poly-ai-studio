# Notebook

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/notebook/…`, and `http://<host>:8080/docs` documents them all.

Pages in Markdown that link to each other. You write them, and a language model helps when you ask it to. Every version is kept in Git, on this machine.

1. **Write.** What you write is saved while you do. **Edit** shows the text, **View** the finished page, and **Split** both next to each other.
2. **Add, rename and delete pages** on the left. The box above them searches in all of them.
3. **Link pages** with `[[Page]]`, `[[Page#Heading]]` or `[[Page|other words]]`; the link button lists the pages there are. A click on a link opens the page, or makes it if there is none. When you rename a page, the links to it follow. Below each page are the pages that link to it.
4. **Ask the model** on the right: "Put this in order by date", "Make a table of it", "Summarize the attached PDF on a new page", "Which pages mention the garden?". It works on the open page unless you say something else, and only on a part of it if you select that first. With the paper clip, or by dropping them there, you can add up to eight files: pictures, PDFs, text and code.
5. **Use it from a chat.** With [Tools](../qwen-chat/README.md#ai-studio-as-a-tool) on, Chat, assistants and characters that are agents can search, read and write your pages. What they write is a version by "Chat" in the history.

Markdown here has tables, tasks (`- [ ]`), footnotes, code in colour, and formulas between dollar signs. HTML is shown as text. Pictures on the web are shown as links, because loading them would tell their server about you.

## History

What you write becomes a version after two minutes without a change, and before the model begins or the history is opened. What the model does for a request is one version, with your request as its title. **History** shows the versions of the open page or of all pages, and what is different in each.

- **Undo this change** takes back only what was changed in that version. What came later stays. If it was in the same lines, that isn't possible, and nothing happens.
- **Go back to this version** makes the page what it was then. That is a new version, so nothing is lost.
- A deleted page comes back when you undo its deletion, in the history of all pages.

If you and the model, or you in two windows, change a page at the same time, nothing is overwritten: the page says so, and you choose which one stays.

## The files

`CONFIG_DIR/notebook/pages` is an ordinary Git repository with a `.md` file for each page, not in folders. You can open it with any editor, or with Obsidian: changes show up here at once. You can also add a remote and push to it. Other files in it are kept in the history, but not shown. `CONFIG_DIR/notebook/chat` has the conversation.

A page's name is that of its file, so it can't have `/ \ : * ? " < > | # ^ [ ]` in it. Upper and lower case don't make a different page.

## Models

The button at the top of the conversation chooses who does the work.

- **Qwen Chat** is on this machine, free and private. It uses the model of the Chat tab, or any other you choose. It has to be able to use tools; turn off "It can see pictures" if it only knows text.
- **Anthropic** and **OpenRouter** use your key from AI Studio's settings, and bill you. The open page, the names of all pages, what the model reads or finds in others, your requests and your files are sent there.

## API

```bash
S=http://localhost:8080/api/notebook

curl $S/pages -H 'Content-Type: application/json' -d '{"name": "Shopping", "text": "milk, eggs"}'
curl $S/run -F prompt="Make this a list with prices" -F page=Shopping -F files=@prices.pdf
curl $S/chat                                                     # until run.state is idle
curl $S/pages/Shopping
```

| Method | Path | Purpose |
|---|---|---|
| GET / POST | `/api/pages` | All pages · a new one: `name`, `text` |
| GET / PUT / DELETE | `/api/pages/{name}` | A page · change it: `text`, and `base`, the `version` it was made from · delete it |
| POST | `/api/pages/{name}/rename` · `…/restore` | Another `name` · make it what it was in a `version` |
| POST | `/api/write` | For models in other chats: adds `text` to the end of a `page`, or makes it. With `replace`, it takes the place of that part, and with `whole`, of everything |
| GET | `/api/search?q=` | Pages with all of these words, or all pages |
| GET | `/api/history?page=` · `/api/history/{version}` | The versions · what is different in one |
| POST | `/api/history/{version}/undo` | Take back what was changed in it |
| GET / PATCH / DELETE | `/api/chat` | What was said and is being done · change some `settings` · forget it |
| POST | `/api/run` · `/api/stop` | Ask for something: `prompt`, `page`, `selection`, `files` · stop |

## Development

```bash
uv run pytest                 # with a stand-in for the models; needs Git

GATEWAY_URL=http://127.0.0.1:8090 uv run notebook serve --port 8113
```

Layout: `src/notebook/` contains `pages.py` (files, commits, history), `links.py` (from page to page), `work.py` (the model's instructions and tools) and `app.py` (FastAPI). The conversation itself is in [services/common](../common/README.md).

After a change of the API: `uv run python -c "import json; from notebook.app import create_app; from notebook.config import Settings; print(json.dumps(create_app(Settings()).openapi(), indent=1))" > openapi.json`
