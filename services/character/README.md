# Character

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/character/…`, and `http://<host>:8080/docs` documents them all.

Characters to chat with, like people in a chat room. It has no models: [Qwen Chat](../qwen-chat/README.md) writes what they say, and [Qwen TTS](../qwen-tts/README.md) or [Chatterbox](../chatterbox/README.md) speaks it.

- Each character has a personality, a backstory, a way of talking, a situation, a picture and a first message. Only the name is needed.
- Characters remember. They note what is worth knowing for good, and you can add, change and delete memories.
- They know what time it is and how long you were away.
- Their voice changes with their mood, with the moment, and within a reply, with the pauses of someone who thinks while talking.
- New voice messages play by themselves. The speaker button turns the voice off, which is faster.
- The microphone button turns speech into text (Whisper).
- A character can have a chat model of its own.
- Replies go on when you close the page. You can stop one, or ask for another one: the old reply stays until the new one is there.

## How a reply is made

1. The chat model gets the character, its memories and the conversation. It answers with JSON: what the character thinks, then the message in up to six parts, then what to remember. Each part has a mood, a direction for the voice ("almost to herself, voice drops") and the seconds of silence before it.
2. The text appears in the chat.
3. The speech service records it.

| | Qwen TTS | Chatterbox |
|---|---|---|
| Mood, tempo, whispering, laughing, … | Each part in its own way, in one request | The nearest of its presets, more or less exaggerated; one request per part |
| Your description, and the directions | Followed | Not possible. They only help the chat model to decide the mood |
| Pauses | Yes | Yes |

**The voice** is a voice file plus a description. The file gives the sound: choose one from the library, upload or record one, or have one made from the description. The description says in your own words how the voice is used: accent, manner, and how it changes when the character is angry, hurt or amused.

With Qwen TTS, the native speakers follow directions directly. For any other voice file it uses Styled Clone: another voice says the text the way it is meant, and is then given the sound of the file. That takes longer.

**Long conversations.** When a conversation takes more than about 24,000 tokens, or more than fits in Qwen Chat's context (`CHAT_CONTEXT`), the oldest part is replaced with a summary for the model. The character's thoughts and directions count too. You still see all of it.

## Speed

The chat model of the default setup fills most of a 24 GB card. For a character that speaks, it leaves 8 GB of the GPU's memory free (`CHARACTER_SPEECH_GB`), so that the speech model fits next to it and both stay loaded from one reply to the next. The part of the chat model that no longer fits waits in RAM, which makes it write a little slower.

- This only concerns characters. The next request to another tool, or to Qwen Chat itself, unloads the others as always, and Qwen Chat's model loads again with the whole GPU. The first spoken reply after that loads both models.
- The native speakers of Qwen TTS are the fastest and need the least room. Other voices take a second model, which changes the sound.
- If the room isn't enough, the speech service first drops what it loaded for other voices. If that doesn't help, it gets the GPU to itself for that reply, and the chat model leaves 4 GB more from then on, until this service starts again. The log says so. To start with more, raise `CHARACTER_SPEECH_GB`.
- With `CHARACTER_SPEECH_GB=0`, the models take turns: each spoken reply loads the chat model, then the speech model.
- The fastest is no voice at all.

## API

```bash
S=http://localhost:8080/api/character

curl $S/characters -H 'Content-Type: application/json' -d '{
  "name": "Mara",
  "personality": "Sarcastic and proud. An insult gets a sharper one back.",
  "voice": {"engine": "qwen-tts", "id": "serena", "description": "Dry and unhurried. Gets quiet instead of loud when angry."}
}'

curl $S/characters/<id>/messages -H 'Content-Type: application/json' -d '{"text": "Nice haircut. Lost a bet?", "wait": true}'
curl $S/characters/<id>/messages/<message id>/audio -o reply.wav
```

Without `wait`, the answer comes at once. Then ask for `GET /characters/<id>/messages` until `state` is `idle`: it is `thinking` while the text is written, and `speaking` while the text is there and being recorded.

`model` gives a character its own chat model, in the forms that `CHAT_MODEL` in [.env.example](../../.env.example) can have. `GET /api/qwen-chat/models` lists those that are on the disk.

## Files

Characters, conversations, memories and pictures are in `CONFIG_DIR/character`, voice messages in `OUTPUTS_DIR/character`, one folder per character. A voice message that is deleted in the file manager can be recorded again with the speaker button under the message.

## Development

```bash
uv run pytest                 # with stand-ins for the other services
GATEWAY_URL=http://127.0.0.1:8080 uv run character serve --port 8103
```

Layout: `src/poly_character/` contains `mind.py` (what the chat model is told and what is made of its answer), `speech.py` (parts to speech requests), `rooms.py` (replies in the making), `studio.py` (the other services), `store.py` (SQLite) and `app.py` (FastAPI).
