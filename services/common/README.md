# Common

Not a service: Python code that several of them share. It is for tools in which a model does the work because someone asked for it in a chat.

| Module | What it does |
| --- | --- |
| `studio_common.agent` | The conversation with a model that uses tools: Qwen Chat, or one of Anthropic's or OpenRouter's through AI Studio's gateway |
| `studio_common.attachments` | Pictures, PDFs and text files that come with a request, as a model can read them. The gateway says with each request how large one can be: it is in AI Studio's settings |
| `studio_common.chats` | What was asked for and done, with its pictures, in a folder |
| `studio_common.runs` | Doing the work, one thing after the other, also after the page is closed |
| `studio_common.screen` | Shows a program that runs in another container, as Selkies streams it. It needs `websockets`, which the services that use it bring |

Browser uses all of it, Draw, Pixel Art, Notebook and n8n all but the screen, Blender the attachments and the screen. Their `pyproject.toml` finds it in `../common`, and their images get it as an
additional build context in `docker-compose.yml`.

```sh
uv run --directory services/common pytest
```
