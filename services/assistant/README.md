# Assistant

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/assistant/…`, and `http://<host>:8080/docs` documents them all.

Assistants with a character of their own, to talk to on their tab or to build an app on. It has no models: [Qwen Chat](../qwen-chat/README.md) writes the replies and has to run too, and [Qwen TTS](../qwen-tts/README.md) or [Chatterbox](../chatterbox/README.md) speaks them.

- An assistant helps with anything, as Qwen Chat does: it thinks, writes code and Markdown, looks at pictures, videos and documents, searches the web, reads pages and calculates.
- It has a personality, a backstory, a temperament, a picture and a voice. Only the name is needed.
- It has instructions: what it is there for, and rules for its answers.
- It remembers what you tell it about yourself, in every chat.
- Replies appear while they are written. You can stop one, ask for another one, and edit your messages; older versions stay.
- Assistants can be saved as JSON files and loaded again. Files with a character from the Character tab work too.

| | Qwen Chat | Assistant | [Character](../character/README.md) |
|---|---|---|---|
| For | Tasks | Tasks, done by someone | A story, or company |
| Personality, memory, voice | No | Yes | Yes |
| Answers | Text of any length, with code and tables | The same | Short chat messages, in parts with a mood each |
| Facts | As good as the model | The same: the character only shows in how things are said | Whatever suits the character |
| Attachments | Yes | Yes | Yes |
| Scene, actions, narrator, several characters | No | No | Yes |

## What it is told

**Instructions** count more than the personality. They are for the job: "You help the users of a cooking app. Give amounts in grams." The personality says how it talks while it does that.

**The temperament** is a slider for each mood, as for characters. It colours the words and gives the voice an undertone.

**Thinking and tools.** The assistant's settings say how much it thinks and whether it may use tools. The buttons under the message box change that until you go to another assistant or reload the page. "Off" is the fastest. Searching the web needs a [SearXNG address](../qwen-chat/README.md#web-search) in Qwen Chat. A web page or a document can contain text that tries to steer the model. The tools include [AI Studio itself](../qwen-chat/README.md#ai-studio-as-a-tool): your notebook, pictures and the other tabs.

**The model** is the one Qwen Chat uses, unless you choose another one for the assistant. Going back and forth between assistants with different models takes time, because each has to load.

## Memory

After each reply, the assistant notes what will still matter weeks from now: your name, what you like, how you want your answers, your plans. It doesn't note what only concerns the task at hand. The chat shows under a reply what it noted.

- Memories belong to the assistant and count in all of its chats, but another assistant doesn't have them.
- You can add, change and delete them in the assistant's settings. The assistant corrects and deletes only those it noted itself, never the ones you wrote.
- If you edit a message or ask for another reply, it forgets what it learned from there on. If you delete a chat, it keeps what it learned there.
- With "remembers" off, it notes nothing and only knows the memories it has.
- When there are more than about 8000 tokens of them, the oldest that it noted itself are left out.

When a conversation no longer fits in Qwen Chat's context (`CHAT_CONTEXT`), its start is replaced with a summary for the model. You still see all of it.

## Voice

An assistant with a voice reads its replies out loud, once the text is there. You don't have to wait for it: the next message ends whatever is still going on. The speaker button under the message box turns the voice off, which is faster, and "Read out loud" under a reply records only that one.

Code, tables and formulas are left out, and so is what comes after the first 3000 characters. The mood goes with what is said: a plain answer sounds neutral. The voice itself works as it does for [characters](../character/README.md#how-a-reply-is-made).

So that the chat and the speech model both stay loaded, the chat model leaves room for the other. `CHARACTER_SPEECH_GB` says how much, for characters and assistants alike: see [Speed](../character/README.md#speed).

## Building an app on it

```bash
S=http://localhost:8080/api/assistant

# Once: make the assistant. The answer has its id
curl $S/assistants -H 'Content-Type: application/json' -d '{
  "name": "Basil",
  "instructions": "You help the users of a cooking app. Give amounts in grams.",
  "personality": "Cheerful, a bit of a perfectionist about pasta.",
  "temperament": {"joy": 40},
  "voice": {"engine": "qwen-tts", "id": "ryan", "description": "Warm and lively"}
}'

# What your app knows already
curl $S/assistants/<id>/memories -H 'Content-Type: application/json' -d '{"text": "The person is allergic to nuts."}'

# Start a chat with a message. "chat_id" in the reply says where to go on
curl $S/assistants/<id>/messages -H 'Content-Type: application/json' -d '{"text": "What can I cook in 20 minutes?", "stream": false}'

# Go on in it, here as a stream, with what the app shows at the moment
curl -N $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{
  "text": "What comes next?",
  "context": "The app shows the recipe Carbonara, step 3 of 7: whisk the eggs.",
  "effort": "off", "tools": false, "speak": false, "utc_offset": 60
}'

# The recording of a reply that has "audio": true
curl $S/chats/<chat id>/messages/<message id>/audio -o reply.wav

# A file for the next message: put the "id" of the answer into "attachments"
curl $S/files -F file=@fridge.jpg

# Words of your own in the assistant's voice, and speech to text
curl $S/assistants/<id>/speak -H 'Content-Type: application/json' -d '{"text": "Your pasta is ready!", "emotion": "joy"}' -o ready.wav
curl $S/transcribe -F audio=@question.wav
```

`context` is what your app knows about this moment. It counts for one reply and isn't stored, so send it again with the next message if it still counts. What always counts belongs in `instructions`, and what is about the person in the memories.

An assistant has one memory, and doesn't tell people apart. If your app has several users, make an assistant for each, for example with `GET /assistants/<id>/export` and `POST /assistants/import`. The password of AI Studio opens everything, so call this API from your server and not from the users' devices.

### Events

A reply comes as server-sent events, each a line `data: {"type": …}`. Lines that start with a colon only keep the connection open.

| `type` | With | Meaning |
|---|---|---|
| `start` | `message`, `status` | The reply so far. It has the `id`, and the `chat_id` |
| `status` | `text` | What is going on before there is text, or nothing |
| `reasoning`, `content` | `text` | More of the thoughts, or of the reply |
| `step` | `step` | What was written so far led to using tools. The text starts over |
| `tool` | `call` | A tool has a result |
| `done` | `message` | The reply is finished. You can send the next message |
| `state` | `state` | What happens after that: `remembering` or `speaking` |
| `update` | `message` | The reply again, first with what was `learned`, then with its recording |

- If you only want the text, stop listening after `done`. The rest goes on by itself.
- `status` of the message is `done`, `stopped` or `error`, with the reason in `error`. If only the voice failed, that is in `speech_error`.
- When the connection is lost, the reply goes on. `GET /chats/<chat id>/stream` picks it up again, and answers 204 if there is nothing to wait for. `POST /chats/<chat id>/stop` ends it.
- With `"stream": false`, the answer is the finished message, after its recording. `"speak": false` makes that faster.
- A message that is sent while a reply is being written gets a 409.

## Files

Assistants, chats, memories and pictures are in `CONFIG_DIR/assistant`, and voice messages in `OUTPUTS_DIR/assistant`. Qwen Chat keeps the attachments, in `CONFIG_DIR/qwen-chat`. They are deleted with the chat, or, if Qwen Chat isn't running then, the next time that something is deleted or this service starts.

## Development

```bash
uv run pytest                 # with stand-ins for the other services
GATEWAY_URL=http://127.0.0.1:8080 uv run assistant serve --port 8105
```

It shares code with Character, which has to be in the folder next to it: moods, voices, the undertone and the way to the other services. That is why `docker-compose.yml` gives the build a second folder (`additional_contexts`, Docker Compose 2.17 or newer). By hand, it is `docker build --build-context character=../character .`

Layout: `src/poly_assistant/` contains `mind.py` (what the chat model is told and what is made of its notes), `replies.py` (replies in the making), `store.py` (SQLite), `export.py` (chats as Markdown), `models.py` (what an assistant is) and `app.py` (FastAPI). The way to the other services and the attachments come from Character.
