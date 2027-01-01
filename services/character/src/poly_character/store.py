"""Characters, their chats and their memories, in one SQLite file. Pictures and recordings are files."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Collection, Optional, Sequence

from pydantic import BaseModel

from .files import delete_recordings, save_recording
from .models import DIRECTOR, NARRATOR, YOU, Me, Part, Profile, Scene, ToolUse, Voice
from .temperament import tint

CHATS = """(
    id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE, scene TEXT NOT NULL, created REAL NOT NULL,
    summary TEXT NOT NULL DEFAULT '', summary_upto INTEGER NOT NULL DEFAULT 0, actions TEXT NOT NULL DEFAULT '{}',
    context TEXT NOT NULL DEFAULT ''
)"""
MESSAGES = """(
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, parts TEXT, thought TEXT NOT NULL DEFAULT '', audio TEXT, voice TEXT, speech_error TEXT, created REAL NOT NULL,
    tools TEXT, character_id TEXT, name TEXT, action TEXT NOT NULL DEFAULT '', context TEXT NOT NULL DEFAULT '',
    yours INTEGER NOT NULL DEFAULT 0, attachments TEXT NOT NULL DEFAULT '[]'
)"""
# chats.character_id is the first character in a chat, and guests are the others. actions: what everyone in it is doing, by id, and by YOU.
# context: what is happening around them.
# messages.character_id is who said it, name what it was called if it is deleted by now, action what the speaker was doing, and context
# what was happening then. yours: you wrote it, whoever says it. attachments: the files that came with it, which Qwen Chat keeps.
# A memory without a chat_id belongs to the character in general. learned_in: the chat it comes from, wherever it is kept.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, avatar INTEGER, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chats {CHATS};
CREATE INDEX IF NOT EXISTS chats_of ON chats(character_id);
CREATE TABLE IF NOT EXISTS guests (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE, UNIQUE (chat_id, character_id)
);
CREATE INDEX IF NOT EXISTS guests_of ON guests(character_id);
CREATE TABLE IF NOT EXISTS messages {MESSAGES};
CREATE INDEX IF NOT EXISTS messages_in ON messages(chat_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    text TEXT NOT NULL, learned INTEGER NOT NULL DEFAULT 0, message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, created REAL NOT NULL,
    chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE, learned_in TEXT REFERENCES chats(id) ON DELETE SET NULL
);
CREATE INDEX IF NOT EXISTS memories_of ON memories(character_id, id);
CREATE INDEX IF NOT EXISTS memories_in ON memories(chat_id);
CREATE INDEX IF NOT EXISTS memories_from ON memories(message_id);
-- Attachments that no message has any more, and that Qwen Chat still has to delete.
CREATE TABLE IF NOT EXISTS trash (file_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


MESSAGE = ("SELECT m.*, coalesce(c.name, m.name) AS called, "
           "coalesce((SELECT p.context FROM messages p WHERE p.chat_id = m.chat_id AND p.id < m.id ORDER BY p.id DESC LIMIT 1), '') AS context_before "
           "FROM messages m LEFT JOIN characters c ON c.id = m.character_id")


class NotFound(LookupError):
    pass


class Store:
    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.avatars, self.outputs = data_dir / "avatars", outputs_dir
        self.avatars.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(data_dir / "characters.db", check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._add_chats(data_dir / "characters-before-chats.db")
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)
        # From before there were agents, several characters in a chat, something happening around them, messages that you write for others, and attachments.
        for table, column, kind in (("messages", "tools", "TEXT"), ("messages", "character_id", "TEXT"), ("messages", "name", "TEXT"),
                                    ("messages", "action", "TEXT NOT NULL DEFAULT ''"), ("chats", "actions", "TEXT NOT NULL DEFAULT '{}'"),
                                    ("messages", "context", "TEXT NOT NULL DEFAULT ''"), ("chats", "context", "TEXT NOT NULL DEFAULT ''"),
                                    ("messages", "yours", "INTEGER NOT NULL DEFAULT 0"), ("messages", "attachments", "TEXT NOT NULL DEFAULT '[]'")):
            if column not in {r["name"] for r in self._db.execute(f"PRAGMA table_info({table})")}:
                self._db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                if column == "yours":
                    self._db.execute("UPDATE messages SET yours = 1 WHERE role = 'user'")
        self._db.execute("UPDATE messages SET character_id = (SELECT character_id FROM chats WHERE id = chat_id) WHERE role = 'character' AND character_id IS NULL")

    def close(self) -> None:
        self._db.close()

    def _run(self, sql: str, *args: Any) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _add_chats(self, backup: Path) -> None:
        """Characters used to have a single conversation each, and its scene in their profile. It becomes their first chat. Older versions
        can't read the database after that, so there is a copy of how it was."""
        columns = {r["name"] for r in self._db.execute("PRAGMA table_info(messages)")}
        if not columns or "chat_id" in columns:
            return
        with sqlite3.connect(backup) as copy:
            self._db.backup(copy)
        copy.close()
        # Foreign keys are still off, so replacing the table of the messages leaves the memories alone.
        self._db.execute("BEGIN IMMEDIATE")
        try:
            self._db.execute(f"CREATE TABLE chats {CHATS}")
            for row in self._db.execute("SELECT * FROM characters").fetchall():
                profile = json.loads(row["profile"])
                scene = Scene(**{key: profile.pop(key, "") for key in ("style", "situation", "user", "greeting")})
                self._db.execute("UPDATE characters SET profile = ? WHERE id = ?", (Profile(**profile).model_dump_json(), row["id"]))
                # The first chat has the character's id, which is what makes the rest simple.
                self._db.execute("INSERT INTO chats (id, character_id, scene, created, summary, summary_upto) VALUES (?, ?, ?, ?, ?, ?)",
                                 (row["id"], row["id"], scene.model_dump_json(), row["created"], row["summary"], row["summary_upto"]))
            self._db.execute(f"CREATE TABLE messages_new {MESSAGES}")
            self._db.execute("INSERT INTO messages_new (id, chat_id, role, text, parts, thought, audio, speech_error, created) "
                             "SELECT id, character_id, role, text, parts, thought, audio, speech_error, created FROM messages")
            self._db.execute("DROP TABLE messages")
            self._db.execute("ALTER TABLE messages_new RENAME TO messages")
            self._db.execute("ALTER TABLE memories ADD COLUMN chat_id TEXT REFERENCES chats(id) ON DELETE CASCADE")
            self._db.execute("ALTER TABLE memories ADD COLUMN learned_in TEXT REFERENCES chats(id) ON DELETE SET NULL")
            self._db.execute("UPDATE memories SET learned_in = character_id WHERE learned = 1")
            self._db.execute("ALTER TABLE characters DROP COLUMN summary")
            self._db.execute("ALTER TABLE characters DROP COLUMN summary_upto")
            self._db.execute("COMMIT")
        except BaseException:
            self._db.execute("ROLLBACK")
            raise

    # ------------------------------------------------------------------ you

    def me(self) -> Me:
        rows = self._all("SELECT value FROM settings WHERE name = 'me'")
        return Me.model_validate_json(rows[0]["value"]) if rows else Me()

    def set_me(self, me: Me) -> None:
        self._run("INSERT OR REPLACE INTO settings (name, value) VALUES ('me', ?)", me.model_dump_json())

    # ------------------------------------------------------------------ every character

    def system_message(self) -> str:
        """Yours for all characters that have none of their own. Empty: the one that comes with this service."""
        rows = self._all("SELECT value FROM settings WHERE name = 'system_message'")
        return rows[0]["value"] if rows else ""

    def set_system_message(self, text: str) -> None:
        if text:
            self._run("INSERT OR REPLACE INTO settings (name, value) VALUES ('system_message', ?)", text)
        else:
            self._run("DELETE FROM settings WHERE name = 'system_message'")

    # ------------------------------------------------------------------ characters

    def list(self) -> list[dict[str, Any]]:
        """Every character with its chats, the one last talked to first."""
        chats: dict[str, list[dict[str, Any]]] = {}
        for chat in self.chats():
            for character_id in chat["characters"]:
                chats.setdefault(character_id, []).append(chat)
        found = [self._character(r) | {"chats": chats.get(r["id"], [])} for r in self._all("SELECT * FROM characters")]
        return sorted(found, key=lambda c: _active(c["chats"][0]) if c["chats"] else c["created"], reverse=True)

    def get(self, character_id: str) -> dict[str, Any]:
        rows = self._all("SELECT * FROM characters WHERE id = ?", character_id)
        if not rows:
            raise NotFound("No such character")
        return self._character(rows[0])

    @staticmethod
    def _character(row: sqlite3.Row) -> dict[str, Any]:
        return {"id": row["id"], **Profile(**json.loads(row["profile"])).model_dump(), "avatar": row["avatar"],
                "created": row["created"], "updated": row["updated"]}

    def create(self, profile: Profile) -> dict[str, Any]:
        character_id, now = uuid.uuid4().hex[:12], time.time()
        self._run("INSERT INTO characters (id, name, profile, created, updated) VALUES (?, ?, ?, ?, ?)",
                  character_id, profile.name, profile.model_dump_json(), now, now)
        return self.get(character_id)

    def update(self, character_id: str, profile: Profile) -> dict[str, Any]:
        before = self.get(character_id)
        self._run("UPDATE characters SET name = ?, profile = ?, updated = ? WHERE id = ?",
                  profile.name, profile.model_dump_json(), time.time(), character_id)
        if profile.temperament != before["temperament"]:
            for chat in self.chats(character_id):
                if chat["character_id"] == character_id:
                    self.greet(chat["id"], chat["greeting"])
        return self.get(character_id)

    def delete(self, character_id: str) -> None:
        """Chats with others go on without it. What it said there stays."""
        gone = self.get(character_id)
        for chat in self.chats(character_id):
            if others := [i for i in chat["characters"] if i != character_id]:
                self.set_characters(chat["id"], others)
            else:
                self.delete_chat(chat["id"])
        self._run("UPDATE messages SET name = ? WHERE character_id = ?", gone["name"], character_id)
        self._run("DELETE FROM characters WHERE id = ?", character_id)
        self.avatar_file(character_id).unlink(missing_ok=True)

    def avatar_file(self, character_id: str) -> Path:
        return self.avatars / f"{character_id}.webp"

    def set_avatar(self, character_id: str, picture: Optional[bytes]) -> dict[str, Any]:
        """``avatar`` is the time of the picture, so that a browser notices a new one."""
        self.get(character_id)
        if picture is None:
            self.avatar_file(character_id).unlink(missing_ok=True)
        else:
            self.avatar_file(character_id).write_bytes(picture)
        self._run("UPDATE characters SET avatar = ? WHERE id = ?", None if picture is None else time.time_ns() // 1_000_000, character_id)
        return self.get(character_id)

    # ------------------------------------------------------------------ chats

    def chats(self, character_id: Optional[str] = None) -> list[dict[str, Any]]:
        """The chats of one character or of all, each with its latest message, the one last talked in first."""
        rows = self._all("SELECT c.*, m.role, m.text, m.attachments, m.created AS at, m.character_id AS speaker FROM chats c LEFT JOIN messages m "
                         "ON m.id = (SELECT max(id) FROM messages WHERE chat_id = c.id) "
                         "WHERE ?1 IS NULL OR c.character_id = ?1 OR c.id IN (SELECT chat_id FROM guests WHERE character_id = ?1)", character_id)
        guests: dict[str, list[str]] = {}
        for g in self._all("SELECT chat_id, character_id FROM guests ORDER BY id"):
            guests.setdefault(g["chat_id"], []).append(g["character_id"])
        found = [self._chat(r, guests.get(r["id"], [])) | {"last": {"role": r["role"], "text": r["text"] or ", ".join(a["name"] for a in json.loads(r["attachments"])), "created": r["at"], "character_id": r["speaker"]}
                                                           if r["role"] else None} for r in rows]
        return sorted(found, key=_active, reverse=True)

    def chat(self, chat_id: str) -> dict[str, Any]:
        rows = self._all("SELECT * FROM chats WHERE id = ?", chat_id)
        if not rows:
            raise NotFound("No such chat")
        return self._chat(rows[0], [g["character_id"] for g in self._all("SELECT character_id FROM guests WHERE chat_id = ? ORDER BY id", chat_id)])

    @staticmethod
    def _chat(row: sqlite3.Row, guests: Sequence[str]) -> dict[str, Any]:
        """``character_id`` is the first of its ``characters``."""
        characters = [row["character_id"], *guests]
        actions = {who: action for who, action in json.loads(row["actions"]).items() if who in (YOU, *characters)}
        return {"id": row["id"], "character_id": row["character_id"], "characters": characters, **Scene(**json.loads(row["scene"])).model_dump(),
                "actions": actions, "context": row["context"], "created": row["created"]}

    def add_chat(self, characters: Sequence[str], scene: Scene) -> dict[str, Any]:
        first, *others = self._existing(characters)
        chat_id = uuid.uuid4().hex[:12]
        self._run("INSERT INTO chats (id, character_id, scene, created) VALUES (?, ?, ?, ?)", chat_id, first, scene.model_dump_json(), time.time())
        if others:
            self.set_characters(chat_id, [first, *others])
        self.greet(chat_id)
        return self.chat(chat_id)

    def set_scene(self, chat_id: str, scene: Scene, characters: Optional[Sequence[str]] = None) -> dict[str, Any]:
        """``characters``: who is in the chat from now on. None: the same as before."""
        before = self.chat(chat_id)
        if characters is not None:
            self.set_characters(chat_id, characters)
        self._run("UPDATE chats SET scene = ? WHERE id = ?", scene.model_dump_json(), chat_id)
        if scene.greeting != before["greeting"] or self.chat(chat_id)["character_id"] != before["character_id"]:
            self.greet(chat_id, before["greeting"])
        return self.chat(chat_id)

    def _existing(self, characters: Sequence[str]) -> list[str]:
        """Each of them once."""
        return [self.get(i)["id"] for i in dict.fromkeys(characters)]

    def set_characters(self, chat_id: str, characters: Sequence[str]) -> None:
        """Who leaves keeps the memories of this chat, for the case of coming back."""
        first, *others = self._existing(characters)
        self._run("UPDATE chats SET character_id = ? WHERE id = ?", first, chat_id)
        self._run("DELETE FROM guests WHERE chat_id = ?", chat_id)
        for character_id in others:
            self._run("INSERT INTO guests (chat_id, character_id) VALUES (?, ?)", chat_id, character_id)

    def set_action(self, chat_id: str, who: str, action: str) -> None:
        """What a character, or YOU, is doing from now on. Empty: nothing in particular."""
        chat = self.chat(chat_id)
        if who not in (YOU, *chat["characters"]):
            raise NotFound("This character isn't in the chat")
        actions = {key: text for key, text in (chat["actions"] | {who: action}).items() if text}
        self._run("UPDATE chats SET actions = ? WHERE id = ?", json.dumps(actions, ensure_ascii=False), chat_id)

    def set_context(self, chat_id: str, context: str) -> None:
        """What is happening around everyone from now on. Empty: nothing in particular."""
        self.chat(chat_id)
        self._run("UPDATE chats SET context = ? WHERE id = ?", context, chat_id)

    def delete_chat(self, chat_id: str) -> None:
        """With its messages and its own memories. What the character learned there for good stays."""
        self.chat(chat_id)
        self._delete_messages("chat_id = ?", chat_id)
        self._run("DELETE FROM chats WHERE id = ?", chat_id)

    # ------------------------------------------------------------------ messages

    def _message(self, row: sqlite3.Row, learned: Optional[list[str]] = None) -> dict[str, Any]:
        """``context``: what is happening from this message on. None: the same as before it."""
        audio, recorded = row["audio"], None
        try:
            recorded = (self.outputs / audio).stat().st_mtime if audio else None
        except OSError:  # deleted in the file manager
            audio = None
        return {"id": row["id"], "role": row["role"], "yours": bool(row["yours"]), "character_id": row["character_id"], "name": row["called"], "action": row["action"],
                "context": row["context"] if row["context"] != row["context_before"] else None, "text": row["text"], "created": row["created"], "audio": audio, "recorded": recorded, "speech_error": row["speech_error"],
                "parts": [Part(**p).model_dump() for p in json.loads(row["parts"])] if row["parts"] else [],
                "voice": json.loads(row["voice"]) if row["voice"] else None, "thought": row["thought"], "learned": learned or [],
                "tools": json.loads(row["tools"]) if row["tools"] else [], "attachments": json.loads(row["attachments"])}

    def messages(self, chat_id: str, limit: int = -1, after: int = 0, before: Optional[int] = None) -> list[dict[str, Any]]:
        """The newest ``limit`` messages, oldest first."""
        rows = self._all(f"{MESSAGE} WHERE m.chat_id = ? AND m.id > ? AND m.id < ? ORDER BY m.id DESC LIMIT ?",
                         chat_id, after, before if before is not None else 2**62, limit)
        learned: dict[int, list[str]] = {}
        for m in self._all("SELECT message_id, text FROM memories WHERE message_id IN (SELECT id FROM messages WHERE chat_id = ?) ORDER BY id", chat_id):
            learned.setdefault(m["message_id"], []).append(m["text"])
        return [self._message(r, learned.get(r["id"])) for r in reversed(rows)]

    def message(self, chat_id: str, message_id: int) -> dict[str, Any]:
        rows = self._all(f"{MESSAGE} WHERE m.id = ? AND m.chat_id = ?", message_id, chat_id)
        if not rows:
            raise NotFound("No such message")
        return self._message(rows[0])

    def is_greeting(self, chat_id: str, message: dict[str, Any]) -> bool:
        """Whether this is the chat's first message, which you wrote for the character."""
        return message["role"] == "character" and message["text"] == self.chat(chat_id)["greeting"] and not self.messages(chat_id, 1, before=message["id"])

    def speaker(self, chat_id: str, message: dict[str, Any]) -> dict[str, Any]:
        """The character that says a message, or for yours the first one in the chat. One that was deleted has a name, but no voice any more."""
        try:
            return self.get(message["character_id"] or self.chat(chat_id)["character_id"])
        except NotFound:
            if not message["character_id"]:
                raise
            return {"id": message["character_id"], "name": message["name"] or "", "voice": None}

    def count(self, chat_id: str) -> int:
        return self._all("SELECT count(*) FROM messages WHERE chat_id = ?", chat_id)[0][0]

    def last(self, chat_id: str) -> Optional[dict[str, Any]]:
        found = self.messages(chat_id, 1)
        return found[0] if found else None

    def add_message(self, chat_id: str, character_id: Optional[str], text: str, parts: Sequence[Part] = (), thought: str = "",
                    tools: Sequence[ToolUse] = (), yours: Optional[bool] = None, attachments: Sequence[dict[str, Any]] = ()) -> int:
        """``character_id``: who says it. None: you; NARRATOR: nobody, it is what happens; DIRECTOR: nobody, it is what you want to happen. ``yours``:
        you wrote it. None: unless it is a character's."""
        role = character_id if character_id in (NARRATOR, DIRECTOR) else "character" if character_id else "user"
        who = character_id if role == "character" else None
        chat = self.chat(chat_id)
        return self._run("INSERT INTO messages (chat_id, role, character_id, action, context, text, parts, thought, tools, created, yours, attachments) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", chat_id, role, who, chat["actions"].get(character_id or YOU, ""), chat["context"], text, _json(parts) if parts else None, thought,
                         _json(tools) if tools else None, time.time(), int(not who if yours is None else yours), json.dumps(list(attachments), ensure_ascii=False)).lastrowid

    def set_text(self, chat_id: str, message_id: int, text: str, parts: Sequence[Part]) -> None:
        """Other words for a message. Its recording, which has the old ones, is gone."""
        self.message(chat_id, message_id)
        self._delete_audio(self._all("SELECT audio FROM messages WHERE id = ?", message_id))
        self._run("UPDATE messages SET text = ?, parts = ?, audio = NULL, speech_error = NULL WHERE id = ?", text, _json(parts) if parts else None, message_id)

    def set_speech_error(self, message_id: int, error: str) -> None:
        self._run("UPDATE messages SET speech_error = ? WHERE id = ?", error, message_id)

    def delete_message(self, chat_id: str, message_id: int, forget: bool = False) -> None:
        """``forget``: also what the character learned from it."""
        self.message(chat_id, message_id)
        if forget:
            self._run("DELETE FROM memories WHERE message_id = ?", message_id)
        self._delete_messages("id = ?", message_id)

    def _delete_messages(self, where: str, value: Any) -> None:
        """With their recordings. Their attachments go to the trash, unless another message has them too."""
        rows = self._all(f"SELECT audio, attachments FROM messages WHERE {where}", value)
        self._delete_audio(rows)
        self._run(f"DELETE FROM messages WHERE {where}", value)
        if files := _files(rows):
            for file_id in files - _files(self._all("SELECT attachments FROM messages WHERE attachments != '[]'")):
                self._run("INSERT OR IGNORE INTO trash VALUES (?)", file_id)

    def trash(self) -> list[str]:
        return [r["file_id"] for r in self._all("SELECT file_id FROM trash")]

    def take_out(self, file_id: str) -> None:
        """Of the trash: it is deleted, or used again."""
        self._run("DELETE FROM trash WHERE file_id = ?", file_id)

    def clear(self, chat_id: str, memories: bool = False) -> None:
        """Start over: no messages but the greeting. ``memories``: also forget what the character learned in this chat."""
        self._delete_messages("chat_id = ?", chat_id)
        if memories:
            self._run("DELETE FROM memories WHERE learned_in = ?", chat_id)
        self.set_summary(chat_id, "", 0)
        self.greet(chat_id)

    def greet(self, chat_id: str, before: str = "") -> None:
        """Put the greeting at the start, unless the conversation is under way already. ``before``: the greeting there was, which it replaces."""
        messages = self.messages(chat_id)
        if any(m["role"] == "user" or m["text"] != before for m in messages):
            return
        for message in messages:
            self.delete_message(chat_id, message["id"])
        chat = self.chat(chat_id)
        if greeting := chat["greeting"]:
            self.add_message(chat_id, chat["character_id"], greeting, [tint(Part(text=greeting), self.get(chat["character_id"])["temperament"])])

    # ------------------------------------------------------------------ recordings

    def set_speech(self, character: dict[str, Any], message: dict[str, Any], wav: bytes, voice: Voice, parts: list[Part]) -> None:
        """The recording of a message, in place of the one it has, and how it was made."""
        audio = save_recording(self.outputs, character, message["id"], message["text"], wav)
        old = self._all("SELECT audio FROM messages WHERE id = ?", message["id"])
        self._run("UPDATE messages SET audio = ?, voice = ?, parts = ?, speech_error = NULL WHERE id = ?", audio, voice.model_dump_json(), _json(parts), message["id"])
        self._delete_audio([r for r in old if r["audio"] != audio])

    def _delete_audio(self, rows: list[sqlite3.Row]) -> None:
        delete_recordings(self.outputs, [r["audio"] for r in rows if r["audio"]])

    # ------------------------------------------------------------------ memory

    def memories(self, character_id: str, chat_id: Optional[str] = None, without: Collection[int] = ()) -> list[dict[str, Any]]:
        """All of a character's, or with ``chat_id`` those it has in that chat: its own and the chat's. ``without``: leaves out what was
        learned with these messages."""
        rows = self._all("SELECT * FROM memories WHERE character_id = ? AND (? IS NULL OR chat_id IS NULL OR chat_id = ?) ORDER BY id",
                         character_id, chat_id, chat_id)
        return [{"id": r["id"], "text": r["text"], "chat_id": r["chat_id"], "learned": bool(r["learned"]), "message_id": r["message_id"], "created": r["created"]}
                for r in rows if r["message_id"] not in without]

    def add_memory(self, character_id: str, text: str, chat_id: Optional[str] = None, learned: bool = False) -> int:
        """One that you wrote, or that comes from a file. ``chat_id``: only for this chat."""
        self.get(character_id)
        self._check_chat(character_id, chat_id)
        return self._run("INSERT INTO memories (character_id, text, chat_id, learned, created) VALUES (?, ?, ?, ?, ?)",
                         character_id, text, chat_id, int(learned), time.time()).lastrowid

    def learn(self, character_id: str, text: str, chat_id: Optional[str], learned_in: str, message_id: int) -> int:
        """One that the character noted with its message ``message_id``."""
        return self._run("INSERT INTO memories (character_id, text, chat_id, learned, learned_in, message_id, created) VALUES (?, ?, ?, 1, ?, ?, ?)",
                         character_id, text, chat_id, learned_in, message_id, time.time()).lastrowid

    def set_memory(self, character_id: str, memory_id: int, text: str) -> None:
        if not self._run("UPDATE memories SET text = ? WHERE id = ? AND character_id = ?", text, memory_id, character_id).rowcount:
            raise NotFound("No such memory")

    def move_memory(self, character_id: str, memory_id: int, chat_id: Optional[str]) -> None:
        """To a chat, or with None to the character in general."""
        self._check_chat(character_id, chat_id)
        if not self._run("UPDATE memories SET chat_id = ? WHERE id = ? AND character_id = ?", chat_id, memory_id, character_id).rowcount:
            raise NotFound("No such memory")

    def _check_chat(self, character_id: str, chat_id: Optional[str]) -> None:
        if chat_id is not None and character_id not in self.chat(chat_id)["characters"]:
            raise NotFound("This character has no such chat")

    def delete_memory(self, character_id: str, memory_id: int) -> None:
        if not self._run("DELETE FROM memories WHERE id = ? AND character_id = ?", memory_id, character_id).rowcount:
            raise NotFound("No such memory")

    def summary(self, chat_id: str) -> tuple[str, int]:
        """What happened up to a message that is too far back to be read again, and which message that is."""
        row = self._all("SELECT summary, summary_upto FROM chats WHERE id = ?", chat_id)
        return (row[0][0], row[0][1]) if row else ("", 0)

    def set_summary(self, chat_id: str, text: str, upto: int) -> None:
        self._run("UPDATE chats SET summary = ?, summary_upto = ? WHERE id = ?", text, upto, chat_id)


def _active(chat: dict[str, Any]) -> float:
    """When something last happened in a chat."""
    return max(chat["created"], chat["last"]["created"] if chat["last"] else 0)


def _files(rows: Sequence[sqlite3.Row]) -> set[str]:
    """The ids of the attachments of these messages."""
    return {a["id"] for r in rows for a in json.loads(r["attachments"])}


def _json(items: Sequence[BaseModel]) -> str:
    return json.dumps([i.model_dump() for i in items], ensure_ascii=False)
