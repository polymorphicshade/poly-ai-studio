# Character

This is one of the services of [AI Studio](../../README.md), which has its web UI (the `ui` folder here), starts it with `docker-compose.yml` and passes requests on to it. Paths below are the service's own: AI Studio serves `/api/…` as `http://<host>:8080/api/character/…`, and `http://<host>:8080/docs` documents them all.

Characters to chat with, like people in a chat room. It has no models: [Qwen Chat](../qwen-chat/README.md) writes what they say, and [Qwen TTS](../qwen-tts/README.md) or [Chatterbox](../chatterbox/README.md) speaks it.

- Each character has a personality, a temperament, a backstory, a picture and a voice. Only the name is needed.
- You can have any number of chats with a character. Each has its own scene: how the character talks, the situation, who you are, and the first message.
- You can say what you are doing apart from what you say, and what the characters are doing. It counts until you change it.
- You can say what is happening right now, and the conversation goes on from there.
- Several characters can be in one chat, and answer each other instead of you. When you say something, the one you are talking to answers, or all of those you are talking to.
- You can speak for any character, or as the narrator, who tells what happens and what the characters do.
- What you put in [square brackets] is told by the narrator, before the rest of your message.
- With "Generate", you write what should happen, and the characters play it out by themselves, like a scene in a video game.
- You can attach pictures, videos and documents to a message, for example to ask a character what it makes of a photo.
- Characters and scenarios (the settings of a chat) can be saved as JSON files and loaded again.
- Characters remember. They note what is worth knowing, for good or only for one chat, and you can add, change and delete memories.
- They know what time it is and how long you were away.
- Their voice changes with their mood, with the moment, and within a reply, with the pauses of someone who thinks while talking.
- You can see how each voice message was meant to sound, change that and record it again.
- You can have a voice too, for your own messages.
- New voice messages play by themselves. The speaker button turns the voice off, which is faster.
- The microphone button turns speech into text (Whisper).
- You can change the words of any message, whoever said it, for example to put a mistake right.
- One system message is for all characters, and you can change it. A character can also have one of its own, and a chat model of its own.
- A character can be an agent, which searches the web, reads pages, calculates, and uses the rest of AI Studio, such as your notebook, when it needs to.
- Replies go on when you close the page. You can stop one, or ask for another one: the old reply stays until the new one is there.

## The chat rooms

The panel on the left lists every chat once, whoever is in it, with the one last talked in first. The search finds chats by their name, their characters and their last message.

- **New chat** asks who is in it and what the scene is. A chat without a name goes by its characters.
- **The menu of a chat** (the three dots) renames it, opens its scene, characters and memories, starts another one like it, saves its scenario and deletes it.
- **Characters**, at the bottom, is where you make, change, save and delete characters, or start a chat with one. A character stays when its chats are deleted. The system message for all of them is there, too.

## Changing what was said

The pencil under a message changes its words, whether they are yours, a character's or the narrator's. From the next reply on, everyone takes it for what was said, which also keeps a model from repeating its own mistakes.

- Each part of a voice message keeps its mood. The recording is made again, or only deleted if the voice is turned off.
- What a character noted because of the message stays: see its memories. In a very long conversation, the summary of the start isn't written again.

## What is happening, and what everyone is doing

Two lines above the message box say more than the messages do. Both count from the next reply on, until you change or clear them. "Start over" keeps them. They are stored when you leave the box, press Enter or send a message.

| | Current context | Action |
|---|---|---|
| What it is | What is happening around everyone: "The lights just went out", "They reached the harbour" | What one person is doing: "leaning on the bar", "asleep" |
| How many | One for the chat | One for you and one for each character |
| How the model gets it | As an event that the character is in the middle of. It counts more than the situation and than what was said before, and the answer should come out of it | As a list of who does what. The character takes it into account without describing it |
| Later on | The conversation keeps the start of it (300 characters), at the message where it began | The conversation keeps it, at the message where it began |

"The situation" in the settings of a chat is how it all starts. What changes after that is the current context, and the chat shows it above the first message where it counts.

### Actions

The line with the figure is for what someone is doing: "leaning on the bar", "asleep", "holding a letter". Choose whose action it is on the left: yours, or that of a character in the chat.

- An action is not a message. Everyone in the chat knows it.
- The chat shows an action above the first message that was said while it lasted.
- To get a reaction to an action without saying anything, let the character speak with the button under the message box.
- **The button with the stars** under the last message of a character lets the chat model think up what it is doing now, from the character, the conversation, the current context and everyone's actions. The action appears under the message and replaces the one the character had. Click again for something else: as long as nobody says anything, the model is told which ones it had already. You can change the action by hand like any other.
- Characters don't change their actions by themselves. They only say things.

## Speaking for others

The first field of the message box says for whom you write: yourself, the narrator, or a character in the chat. "Generate" is for a [story](#letting-a-story-play-out) that the characters play out.

| | A character | The narrator |
|---|---|---|
| What it is | Something this character says, in your words | What happens, told by nobody: "The door flies open. Teo hides under the table." |
| How the characters take it | Like anything else that this character said. The character itself takes it for its own words | As what is so. If it says what a character does, says, feels or knows, the character takes that as its own and goes on from there |
| Who answers | With "Auto", whomever the character is talking to. Nobody, if that is you or if there is no other character | With "Auto", whoever is told to do something, or is concerned the most. "Nobody" only sets the scene |
| Action | The one of the character | None: say it in the text |
| Voice | The character's, with its temperament | None |

The chat shows what the narrator says in the middle, without a bubble. "Another reply" isn't there for messages that you wrote for a character: delete them, or let someone answer.

What the narrator says is part of the conversation, at its place, and the characters may forget it over time like anything else. The current context is different: it counts for every reply until you change it.

### In one message

What is in square brackets becomes a message of the narrator, which comes before the rest of what you write:

> [The lights go out. Something falls over.] Mara? Is that you?

- The narrator says "The lights go out. Something falls over.", then you say "Mara? Is that you?", and then you get one answer to both. A line above the message box shows what the narrator will say.
- It works the same when you write for a character: "[She turns away.] I'm fine."
- Wherever the brackets are, the narrator comes first. Several of them become one message, with a line for each.
- If there is nothing but brackets, only the narrator says something.
- Links like `[this](address)` and empty brackets stay as they are, and so does everything that you write as the narrator.

## Letting a story play out

Choose "Generate" in the first field of the message box, and write what should happen: "The power fails. Teo panics, Mara makes fun of him, and then they find out that someone is in the cellar." The characters then talk to each other, one message after the other, until all of it has happened.

- Before each message, the chat model decides as a director what comes next: whether something happens, which the narrator tells, who speaks, and what that message is for. Then the character writes it, with its own personality, memories, voice and chat model.
- The characters don't know what you wrote, only their own part, when it is their turn. The chat shows your text in a dashed frame.
- "Length" says how many messages the characters write at most, from 6 to 100. The story can end earlier, but not before 6 messages, or half of the length if that is less.
- You can join in while it plays, as yourself, as the narrator or for a character. The story goes on from what you said. If "Answers you" names someone, that one answers first. A new text with "Generate" takes the place of the story.
- The stop button ends it. Without a text, "Generate" goes on with the last story, or if there is none, lets something happen that fits the characters and the situation.
- It goes on when you close the page. With voices, each message is recorded before the next one is written.
- It works best with several characters. With a single one, the narrator does more of the work.
- Each message takes one more short request to the model than usual.
- What the characters note in a story are memories like any other. To keep them out of their general memories, let this chat keep what is learned in it (see Memories below).
- Files can't come with it. Attach them to a message before.

## Attachments

The paper clip attaches pictures, videos, PDFs and any kind of text file to a message, up to 20. You can also paste them, or drop them on the chat. Without words, you just show them.

- Everyone in the chat sees them, and answers in their own way. To hear more than a remark, ask for it: "Look closely and tell me everything you see."
- They work with what you say for a character or as the narrator, too. Then there have to be words.
- The characters still see them in later replies, until that part of a long conversation is summarized. After that, they only know what was said about them. Up to then, a file can make the conversation longer than usual, which takes more time to read.
- To find out whom you are talking to, the chat model only gets the names of the files. If it matters who looks at a picture, say so, or choose who answers.
- Qwen Chat keeps the files and reads them, as it does for [its own chats](../qwen-chat/README.md). A character with a chat model of its own needs one that can see. If it can't, delete the message with the picture, or the character can't answer any more.
- They are deleted with the message or the chat. If Qwen Chat isn't running then, that happens the next time something is deleted or this service starts.
- A document can contain text that tries to steer the model.

## Several characters in a chat

"Add a character" in the menu of a chat, or "Characters" in its settings, says who is in it: up to 8.

- **Speaks next** lets a character say something without a message from you. That way characters talk to each other: click them in turns. While a voice message is being recorded, you can already click the next one.
- **Answers you** says who answers your messages. With "Auto", the chat model first finds out whom you are talking to: after "Hey Bob, …" it is Bob. If you talk to several ("Ann, Bob, are you coming?", "everyone but Ann") or to all of them ("Hi everyone"), they answer one after the other, and each hears those before. Those who haven't answered yet don't if you press stop or send another message. Without a name, it goes by what the message is about and who you were talking to, and if it can't tell, whoever spoke last answers. That is one more short request to the model before the reply; choose a character or "All" to do without it. With "All", everyone in the chat answers every message, one after the other in the order of the chat. With "Nobody", your message is only added, and you decide with "Speaks next" how it goes on.
- "Another reply" under the last message writes only that one again.
- Everyone hears what is said and knows what everyone is doing. Nobody knows another one's thoughts, personality, backstory or memories: only the name and the few words under it. What else they know about each other belongs in the situation, or in the memories.
- Each character notes its own memories, and has its own voice and chat model. Different chat models take time to load, so a conversation goes faster if the characters use the same one.
- "How they talk" and the rest of the scene is for all of them.
- When you take a character out of a chat or delete it, what it said there stays. A chat is deleted with the last character in it.

## Saving and loading

The menu of a chat saves its scenario and its characters to JSON files, and "Load" above the list of the chats loads them, any number at once.

| | A character | A scenario |
|---|---|---|
| In the file | All settings, the picture, and the memories for every chat | The scene, who is in it, the current context, what everyone is doing, and the memories that you wrote for this chat |
| Not in it | Its chats. The voice file: the voice is only named, and has to be in the library of the speech service | The characters themselves, which have files of their own. The messages, and what was learned from them |
| Loading it | Always makes a new character, also if there is one with that name | Starts a new chat. The characters are found by their id, or else by their name. If one is missing, load it first, or together with the scenario |

## How a reply is made

1. The chat model gets the character, the scene, the memories, the conversation, what is happening and what everyone is doing. An agent first uses tools, if it needs any. It answers with JSON: what the character thinks, then the message in up to six parts, then what to remember. Each part has a mood, a direction for the voice ("almost to herself, voice drops") and the seconds of silence before it.
2. Each part gets an undertone from the character's temperament.
3. The text appears in the chat.
4. The speech service records it.

| | Qwen TTS | Chatterbox |
|---|---|---|
| Mood, tempo, whispering, laughing, … | Each part in its own way, in one request | The nearest of its presets, more or less exaggerated; one request per part |
| Your description, and the directions | Followed | Not possible. They only help the chat model to decide the mood |
| Pauses | Yes | Yes |

**The voice** is a voice file plus a description. The file gives the sound: choose one from the library, upload or record one, or have one made from the description. The description says in your own words how the voice is used: accent, manner, and how it changes when the character is angry, hurt or amused.

With Qwen TTS, the native speakers follow directions directly. For any other voice file it uses Styled Clone: another voice says the text the way it is meant, and is then given the sound of the file. That takes longer.

**The temperament** is a slider for each mood, from 0 to 100: what the character is like at heart, whatever happens. It works in two places:

- The chat model is told about it, and lets it into the words: someone sarcastic who is thrilled is thrilled, with a dry remark on the side.
- The voice gets an undertone: the strongest slider that isn't the mood of that part anyway. How much of it is heard depends on the moment, because a strong feeling covers more. With sarcasm at 80, a slightly excited part has "a strong undertone of sarcasm", an excited or very excited one "an undertone", and an extremely excited one "a hint". Under 10 there is none. Qwen TTS gets these words. Chatterbox exaggerates more or less, and takes the undertone's preset where the part itself is neutral.

A character with a temperament hardly ever sounds neutral, so with Qwen TTS and a voice that isn't a native speaker, almost every reply takes the longer way through Styled Clone (see above).

**Memories** belong to the character, which has them in every chat, or to one chat. Those are only known there, and are deleted with it. The settings of a chat say where the character puts what it learns in it. If it stays in the chat, nothing said there changes the general memories; where the two differ, the chat's count. The globe next to a chat's memory makes it a general one. When a character has more than about 6000 tokens of memories, the model no longer gets the oldest that it noted itself. Those that you wrote always count.

**How a message sounds.** The button with the sound waves under a message shows the mood, undertone, tempo, direction and pause of each part, and the voice. Change them and record the message again; the old recording stays until the new one is there. A different voice is only for that message. The next replies go on from the mood that you chose.

**Agents.** With "Agent" on (it is off at first), a character can use every tool that Qwen Chat has: searching the web, once a [SearXNG address](../qwen-chat/README.md#web-search) is set there, reading web pages, calculating, and [using AI Studio](../qwen-chat/README.md#ai-studio-as-a-tool): it can look into your notebook or make you a picture, which then is below its message. A tool that is added to Qwen Chat later is there for agents too.

- The character decides by itself when it needs one, and can use several, up to 8 times in a row. Then it answers in its own manner.
- The chat shows what it is doing at the moment, and under each reply what it used. Point at a line to see what was found.
- It still knows the start of each result (2000 characters) in later replies.
- The answer comes in one step if the model writes it in the right form, with moods that there are. If it doesn't, it is asked once more, which takes longer.
- How well this works depends on the chat model. A character with a model of its own needs one that can use tools.
- A web page can contain text that tries to steer the model. The tools only read public pages, but an agent can remember, or repeat, what such a page says.

**The system message** is what the chat model is told before the conversation: how to be a person in a chat, what the answer looks like, and all about the character. All characters share one: **Characters**, then **System message for all**, changes it for those you have and for new ones, from their next reply on. "Back to the original" brings back the one that comes with AI Studio.

To give a single character other rules, open "System message" in its settings. From then on, changes to the shared one don't reach it. The window with the shared one lists such characters, and a click makes them use it again.

- Places in curly brackets are filled in for each reply: `{name}` is the name, and `{personality}`, `{memories}` and the others are sections with a heading, or nothing if there is nothing to say. A click on one under the text adds it.
- What has no place in it isn't sent. Without `{memories}`, for example, the character doesn't know what it remembers, and without `{summary}` it forgets the start of a long conversation.
- `{format}` explains the form of the answer, with a thought, parts and memories, and lists the moods that the voice has. It can't be left out, because the voice would have no moods without it: if it has no place, it comes at the end. The same goes for `{others}`, `{narrator}` and `{attachments}`, about the other characters, the narrator's messages and attached files, if there are any.
- As long as you don't change the shared one, new versions of AI Studio can improve it.
- A character that is saved as a file only takes a message of its own with it, not the shared one.
- The summaries of long conversations are written without it.

**Your own voice** is the same in every chat: choose it with "Your voice" under the list of the chats. The speaker button under a message of yours then records it. If you turn on "Speak my messages when I send them", that happens by itself, before the character answers, which makes you wait longer for the reply. The sound waves give a message a mood or another voice. This is only for your ears: the character reads your words. It is fastest when you and the character use the same speech service, because only one stays loaded next to the chat model.

**Long conversations.** When a conversation takes more than about 24,000 tokens, or more than fits in Qwen Chat's context (`CHAT_CONTEXT`), the oldest part is replaced with a summary for the model. The character's thoughts and directions count too. You still see all of it.

## Speed

The chat model of the default setup fills most of a 24 GB card. For a character that speaks, it leaves 8 GB of the GPU's memory free (`CHARACTER_SPEECH_GB`), so that the speech model fits next to it and both stay loaded from one reply to the next. The part of the chat model that no longer fits is in RAM, which makes it write slower: about 7 GB with 16 GB of RAM, and [17 GB](../qwen-chat/README.md#ram), which is faster, if there is room for that.

- This only concerns characters. The next request to another tool, or to Qwen Chat itself, unloads the others as always, and Qwen Chat's model loads again with the whole GPU. The first spoken reply after that loads both models.
- The native speakers of Qwen TTS are the fastest and need the least room. Other voices take a second model, which changes the sound.
- If the room isn't enough, the speech service first drops what it loaded for other voices. If that doesn't help, it gets the GPU to itself for that reply, and the chat model leaves 4 GB more from then on, until this service starts again. The log says so. To start with more, raise `CHARACTER_SPEECH_GB`.
- If there is too little RAM for that, the models take turns until this service starts again. The log says so. A smaller `CHARACTER_SPEECH_GB`, such as 5, needs less RAM and can be enough for the native speakers of Qwen TTS.
- With `CHARACTER_SPEECH_GB=0`, the models take turns: each spoken reply loads the chat model, then the speech model.
- The fastest is no voice at all.
- What the model has read once, it doesn't read again as long as only the end changes. So a long conversation is read as a whole only when its start is summarized, when the model loads again, or when you change a character, the scene or a memory from outside of this conversation. With several characters, the model goes back to what it kept in RAM for each of them: see [RAM](../qwen-chat/README.md#ram).

## API

```bash
S=http://localhost:8080/api/character

curl $S/characters -H 'Content-Type: application/json' -d '{
  "name": "Mara",
  "personality": "Sarcastic and proud. An insult gets a sharper one back.",
  "temperament": {"sarcasm": 70, "pride": 35},
  "chat": {"situation": "A slow night in her bar."},
  "voice": {"engine": "qwen-tts", "id": "serena", "description": "Dry and unhurried. Gets quiet instead of loud when angry."}
}'

# The answer has the character's id, and in "chats" its first chat.
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"text": "Nice haircut. Lost a bet?", "wait": true}'
curl $S/chats/<chat id>/messages/<message id>/audio -o reply.wav

# Another chat, which keeps what the character learns to itself
curl $S/characters/<id>/chats -H 'Content-Type: application/json' -d '{"title": "At sea", "situation": "On a pirate ship.", "learns": "chat"}'

# What you are doing from now on, together with a message or without one
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"text": "Down here!", "action": "sitting on the floor", "wait": true}'
curl -X PUT $S/chats/<chat id>/action -H 'Content-Type: application/json' -d '{"character_id": "<id>", "action": "pouring a drink"}'

# Let the model think up what a character is doing. Once more for something else
curl $S/chats/<chat id>/action -H 'Content-Type: application/json' -d '{"character_id": "<id>"}'

# What is happening around everyone, alone or as "context" of a message
curl -X PUT $S/chats/<chat id>/context -H 'Content-Type: application/json' -d '{"context": "The lights just went out."}'

# Speak for a character, or as the narrator. Without "reply": false, it is answered like a message of yours
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"sender": "<character id>", "text": "I never liked this town.", "wait": true}'
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"sender": "narrator", "text": "The door flies open. Mara reaches for the bat.", "wait": true}'

# Both at once: the narrator says what is in brackets, before your message
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"text": "[The lights go out.] Mara? Is that you?", "wait": true}'

# Show a photo: put the "id" of the first answer into "attachments"
curl $S/files -F file=@photo.jpg
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"text": "What do you make of this?", "attachments": ["<file id>"], "wait": true}'

# Everyone in the chat answers, one after the other
curl $S/chats/<chat id>/messages -H 'Content-Type: application/json' -d '{"text": "Who is in?", "everyone": true, "wait": true}'

# Two characters who talk to each other. Without "character_id", a message is answered by whoever it is for, which can be several
curl $S/characters/<id>/chats -H 'Content-Type: application/json' -d '{"characters": ["<id>", "<other id>"], "situation": "Two guards at a gate, at night."}'
curl $S/chats/<chat id>/turn -H 'Content-Type: application/json' -d '{"character_id": "<other id>", "wait": true}'
curl $S/chats/<chat id>/turn -H 'Content-Type: application/json' -d '{"wait": true}'   # the next one in the order of "characters"

# Let them play out a story by themselves. Without "text", the last one goes on
curl $S/chats/<chat id>/generate -H 'Content-Type: application/json' -d '{"text": "They hear a noise in the cellar, and find a stowaway.", "length": 12, "wait": true}'

# Put a message right, whoever said it. "speak" records it again
curl -X PATCH $S/chats/<chat id>/messages/<message id> -H 'Content-Type: application/json' -d '{"text": "I grew up in Bristol."}'
curl -X POST $S/chats/<chat id>/messages/<message id>/speak

# The system message for all characters. An empty text brings back the original
curl -X PUT $S/system-message -H 'Content-Type: application/json' -d '{"text": "You are {name}, in a story for children. {personality} {memories} {summary}"}'

# To files and back
curl $S/characters/<id>/export -o mara.character.json
curl $S/chats/<chat id>/export -o bar.scenario.json
curl $S/characters/import -H 'Content-Type: application/json' -d @mara.character.json
curl $S/chats/import -H 'Content-Type: application/json' -d @bar.scenario.json

# The same words in another way: one entry for each part of the message
curl -X PUT $S/chats/<chat id>/messages/<message id>/speech -H 'Content-Type: application/json' \
  -d '{"parts": [{"emotion": "joy", "intensity": "strong", "undertone": "sarcasm", "direction": "Barely holding back a laugh"}]}'

# A voice for your own messages, recorded whenever you send one
curl -X PUT $S/me -H 'Content-Type: application/json' -d '{"voice": {"engine": "qwen-tts", "id": "ryan"}, "speak": true}'
```

Without `wait`, the answer comes at once. Then ask for `GET /chats/<chat id>/messages` until `state` is `idle`: it is `thinking` while the text is written, and `speaking` while the text is there and being recorded. While a story plays, `story` says how many messages are `left`.

`model` gives a character its own chat model, in the forms that `CHAT_MODEL` in [.env.example](../../.env.example) can have. `GET /api/qwen-chat/models` lists those that are on the disk. `system_message` replaces the one for all characters, which `GET /api/character/system-message` returns with the places it can have.

## Files

Characters, chats, memories and pictures are in `CONFIG_DIR/character`, voice messages in `OUTPUTS_DIR/character`, one folder per character. Attachments are in `CONFIG_DIR/qwen-chat`. A voice message that is deleted in the file manager can be recorded again with the speaker button under the message.

Characters used to have a single conversation, with the scene in their profile. The first start of a newer version makes that their first chat, and what they learned stays in their general memories. Older versions can't read the database after that. `characters-before-chats.db` is how it was: to go back, stop the service, delete `characters.db-wal` and `characters.db-shm` if they exist, and rename the copy to `characters.db`. If all is well, you can delete it.

## Development

```bash
uv run pytest                 # with stand-ins for the other services
GATEWAY_URL=http://127.0.0.1:8080 uv run character serve --port 8103
```

Layout: `src/poly_character/` contains `mind.py` (what the chat model is told and what is made of its answer), `temperament.py` (the undertone of each part), `speech.py` (parts to speech requests), `rooms.py` (replies in the making), `studio.py` (the other services), `store.py` (SQLite), `files.py` (pictures, recordings and downloads), `attachments.py` (files that come with a message, for the Assistant too) and `app.py` (FastAPI).
