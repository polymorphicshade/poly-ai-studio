"""Characters, their chats and their memories, in one SQLite file. Pictures and recordings are files."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Collection, Optional, Sequence

from pydantic import BaseModel

from .models import Me, Part, Profile, Scene, ToolUse, Voice
from .temperament import tint

CHATS = """(
    id TEXT PRIMARY KEY, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE, scene TEXT NOT NULL, created REAL NOT NULL,
    summary TEXT NOT NULL DEFAULT '', summary_upto INTEGER NOT NULL DEFAULT 0
)"""
MESSAGES = """(
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, parts TEXT, thought TEXT NOT NULL DEFAULT '', audio TEXT, voice TEXT, speech_error TEXT, created REAL NOT NULL,
    tools TEXT
)"""
# A memory without a chat_id belongs to the character in general. learned_in: the chat it comes from, wherever it is kept.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, avatar INTEGER, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chats {CHATS};
CREATE INDEX IF NOT EXISTS chats_of ON chats(character_id);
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
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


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
        if "tools" not in {r["name"] for r in self._db.execute("PRAGMA table_info(messages)")}:  # from before there were agents
            self._db.execute("ALTER TABLE messages ADD COLUMN tools TEXT")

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
                self._db.execute("INSERT INTO chats VALUES (?, ?, ?, ?, ?, ?)", (row["id"], row["id"], scene.model_dump_json(), row["created"],
                                                                               row["summary"], row["summary_upto"]))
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

    # ------------------------------------------------------------------ characters

    def list(self) -> list[dict[str, Any]]:
        """Every character with its chats, the one last talked to first."""
        chats: dict[str, list[dict[str, Any]]] = {}
        for chat in self.chats():
            chats.setdefault(chat["character_id"], []).append(chat)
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
                self.greet(chat["id"])
        return self.get(character_id)

    def delete(self, character_id: str) -> None:
        self.get(character_id)
        for chat in self.chats(character_id):
            self.delete_chat(chat["id"])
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
        rows = self._all("SELECT c.*, m.role, m.text, m.created AS at FROM chats c LEFT JOIN messages m "
                         "ON m.id = (SELECT max(id) FROM messages WHERE chat_id = c.id) WHERE ? IS NULL OR c.character_id = ?", character_id, character_id)
        found = [self._chat(r) | {"last": {"role": r["role"], "text": r["text"], "created": r["at"]} if r["role"] else None} for r in rows]
        return sorted(found, key=_active, reverse=True)

    def chat(self, chat_id: str) -> dict[str, Any]:
        rows = self._all("SELECT * FROM chats WHERE id = ?", chat_id)
        if not rows:
            raise NotFound("No such chat")
        return self._chat(rows[0])

    @staticmethod
    def _chat(row: sqlite3.Row) -> dict[str, Any]:
        return {"id": row["id"], "character_id": row["character_id"], **Scene(**json.loads(row["scene"])).model_dump(), "created": row["created"]}

    def add_chat(self, character_id: str, scene: Scene) -> dict[str, Any]:
        self.get(character_id)
        chat_id = uuid.uuid4().hex[:12]
        self._run("INSERT INTO chats (id, character_id, scene, created) VALUES (?, ?, ?, ?)", chat_id, character_id, scene.model_dump_json(), time.time())
        self.greet(chat_id)
        return self.chat(chat_id)

    def set_scene(self, chat_id: str, scene: Scene) -> dict[str, Any]:
        before = self.chat(chat_id)
        self._run("UPDATE chats SET scene = ? WHERE id = ?", scene.model_dump_json(), chat_id)
        if scene.greeting != before["greeting"]:
            self.greet(chat_id)
        return self.chat(chat_id)

    def delete_chat(self, chat_id: str) -> None:
        """With its messages and its own memories. What the character learned there for good stays."""
        self.chat(chat_id)
        self._delete_audio(self._all("SELECT audio FROM messages WHERE chat_id = ?", chat_id))
        self._run("DELETE FROM chats WHERE id = ?", chat_id)

    # ------------------------------------------------------------------ messages

    def _message(self, row: sqlite3.Row, learned: Optional[list[str]] = None) -> dict[str, Any]:
        audio, recorded = row["audio"], None
        try:
            recorded = (self.outputs / audio).stat().st_mtime if audio else None
        except OSError:  # deleted in the file manager
            audio = None
        return {"id": row["id"], "role": row["role"], "text": row["text"], "created": row["created"], "audio": audio, "recorded": recorded, "speech_error": row["speech_error"],
                "parts": [Part(**p).model_dump() for p in json.loads(row["parts"])] if row["parts"] else [],
                "voice": json.loads(row["voice"]) if row["voice"] else None, "thought": row["thought"], "learned": learned or [],
                "tools": json.loads(row["tools"]) if row["tools"] else []}

    def messages(self, chat_id: str, limit: int = -1, after: int = 0, before: Optional[int] = None) -> list[dict[str, Any]]:
        """The newest ``limit`` messages, oldest first."""
        rows = self._all("SELECT * FROM messages WHERE chat_id = ? AND id > ? AND id < ? ORDER BY id DESC LIMIT ?",
                         chat_id, after, before if before is not None else 2**62, limit)
        learned: dict[int, list[str]] = {}
        for m in self._all("SELECT message_id, text FROM memories WHERE message_id IN (SELECT id FROM messages WHERE chat_id = ?) ORDER BY id", chat_id):
            learned.setdefault(m["message_id"], []).append(m["text"])
        return [self._message(r, learned.get(r["id"])) for r in reversed(rows)]

    def message(self, chat_id: str, message_id: int) -> dict[str, Any]:
        rows = self._all("SELECT * FROM messages WHERE id = ? AND chat_id = ?", message_id, chat_id)
        if not rows:
            raise NotFound("No such message")
        return self._message(rows[0])

    def count(self, chat_id: str) -> int:
        return self._all("SELECT count(*) FROM messages WHERE chat_id = ?", chat_id)[0][0]

    def last(self, chat_id: str) -> Optional[dict[str, Any]]:
        found = self.messages(chat_id, 1)
        return found[0] if found else None

    def add_message(self, chat_id: str, role: str, text: str, parts: Sequence[Part] = (), thought: str = "",
                    tools: Sequence[ToolUse] = ()) -> int:
        self.chat(chat_id)
        return self._run("INSERT INTO messages (chat_id, role, text, parts, thought, tools, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         chat_id, role, text, _json(parts) if parts else None, thought, _json(tools) if tools else None, time.time()).lastrowid

    def set_speech_error(self, message_id: int, error: str) -> None:
        self._run("UPDATE messages SET speech_error = ? WHERE id = ?", error, message_id)

    def delete_message(self, chat_id: str, message_id: int, forget: bool = False) -> None:
        """``forget``: also what the character learned from it."""
        self.message(chat_id, message_id)
        if forget:
            self._run("DELETE FROM memories WHERE message_id = ?", message_id)
        self._delete_audio(self._all("SELECT audio FROM messages WHERE id = ?", message_id))
        self._run("DELETE FROM messages WHERE id = ?", message_id)

    def clear(self, chat_id: str, memories: bool = False) -> None:
        """Start over: no messages but the greeting. ``memories``: also forget what the character learned in this chat."""
        self._delete_audio(self._all("SELECT audio FROM messages WHERE chat_id = ?", chat_id))
        self._run("DELETE FROM messages WHERE chat_id = ?", chat_id)
        if memories:
            self._run("DELETE FROM memories WHERE learned_in = ?", chat_id)
        self.set_summary(chat_id, "", 0)
        self.greet(chat_id)

    def greet(self, chat_id: str) -> None:
        """Put the greeting at the start, unless the conversation is under way already."""
        if self._all("SELECT 1 FROM messages WHERE chat_id = ? AND role = 'user' LIMIT 1", chat_id):
            return
        for message in self.messages(chat_id):
            self.delete_message(chat_id, message["id"])
        chat = self.chat(chat_id)
        if greeting := chat["greeting"]:
            self.add_message(chat_id, "character", greeting, [tint(Part(text=greeting), self.get(chat["character_id"])["temperament"])])

    # ------------------------------------------------------------------ recordings

    def set_speech(self, character: dict[str, Any], message: dict[str, Any], wav: bytes, voice: Voice, parts: list[Part]) -> None:
        """The recording of a message, in place of the one it has, and how it was made."""
        audio = self._save_audio(character, message, wav)
        old = self._all("SELECT audio FROM messages WHERE id = ?", message["id"])
        self._run("UPDATE messages SET audio = ?, voice = ?, parts = ?, speech_error = NULL WHERE id = ?", audio, voice.model_dump_json(), _json(parts), message["id"])
        self._delete_audio([r for r in old if r["audio"] != audio])

    def _save_audio(self, character: dict[str, Any], message: dict[str, Any], wav: bytes) -> str:
        """In a folder per character, with the words next to it, as the file manager shows them."""
        slug = re.sub(r"[^\w-]+", "-", character["name"], flags=re.UNICODE).strip("-_")[:40] or "character"
        name = f"{slug}-{character['id'][:6]}/{time.strftime('%Y%m%d-%H%M%S')}-{message['id']}"
        file = self.outputs / f"{name}.wav"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(wav)
        file.with_suffix(".txt").write_text(message["text"], encoding="utf-8")
        return f"{name}.wav"

    def _delete_audio(self, rows: list[sqlite3.Row]) -> None:
        for name in (r["audio"] for r in rows if r["audio"]):
            file = self.outputs / name
            file.unlink(missing_ok=True)
            file.with_suffix(".txt").unlink(missing_ok=True)
            if file.parent.is_dir() and not any(file.parent.iterdir()):
                file.parent.rmdir()

    # ------------------------------------------------------------------ memory

    def memories(self, character_id: str, chat_id: Optional[str] = None, without: Collection[int] = ()) -> list[dict[str, Any]]:
        """All of a character's, or with ``chat_id`` those it has in that chat: its own and the chat's. ``without``: leaves out what was
        learned with these messages."""
        rows = self._all("SELECT * FROM memories WHERE character_id = ? AND (? IS NULL OR chat_id IS NULL OR chat_id = ?) ORDER BY id",
                         character_id, chat_id, chat_id)
        return [{"id": r["id"], "text": r["text"], "chat_id": r["chat_id"], "learned": bool(r["learned"]), "created": r["created"]}
                for r in rows if r["message_id"] not in without]

    def add_memory(self, character_id: str, text: str, chat_id: Optional[str] = None) -> int:
        """One that you wrote. ``chat_id``: only for this chat."""
        self.get(character_id)
        self._check_chat(character_id, chat_id)
        return self._run("INSERT INTO memories (character_id, text, chat_id, created) VALUES (?, ?, ?, ?)", character_id, text, chat_id, time.time()).lastrowid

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
        if chat_id is not None and self.chat(chat_id)["character_id"] != character_id:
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


def _json(items: Sequence[BaseModel]) -> str:
    return json.dumps([i.model_dump() for i in items], ensure_ascii=False)
