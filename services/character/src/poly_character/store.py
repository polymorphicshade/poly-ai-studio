"""Characters, their conversations and their memories, in one SQLite file. Pictures and recordings are files."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Collection, Optional

from .models import Part, Profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, profile TEXT NOT NULL, avatar INTEGER, created REAL NOT NULL, updated REAL NOT NULL,
    summary TEXT NOT NULL DEFAULT '', summary_upto INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    role TEXT NOT NULL, text TEXT NOT NULL, parts TEXT, thought TEXT NOT NULL DEFAULT '', audio TEXT, speech_error TEXT, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_of ON messages(character_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    text TEXT NOT NULL, learned INTEGER NOT NULL DEFAULT 0, message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS memories_of ON memories(character_id, id);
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
        self._db.execute("PRAGMA foreign_keys=ON")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    def _run(self, sql: str, *args: Any) -> sqlite3.Cursor:
        with self._lock:
            return self._db.execute(sql, args)

    def _all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    # ------------------------------------------------------------------ characters

    def list(self) -> list[dict[str, Any]]:
        """Every character with its latest message, the one last talked to first."""
        rows = self._all("SELECT c.*, m.role, m.text, m.created AS at FROM characters c LEFT JOIN messages m "
                         "ON m.id = (SELECT max(id) FROM messages WHERE character_id = c.id) ORDER BY coalesce(m.created, c.created) DESC")
        return [self._character(r) | {"last": {"role": r["role"], "text": r["text"], "created": r["at"]} if r["role"] else None} for r in rows]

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
        self.greet(character_id)
        return self.get(character_id)

    def update(self, character_id: str, profile: Profile) -> dict[str, Any]:
        before = self.get(character_id)
        self._run("UPDATE characters SET name = ?, profile = ?, updated = ? WHERE id = ?",
                  profile.name, profile.model_dump_json(), time.time(), character_id)
        if profile.greeting != before["greeting"]:
            self.greet(character_id)
        return self.get(character_id)

    def delete(self, character_id: str) -> None:
        self.get(character_id)
        self.clear(character_id)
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

    # ------------------------------------------------------------------ messages

    def _message(self, row: sqlite3.Row, learned: Optional[list[str]] = None) -> dict[str, Any]:
        audio = row["audio"]
        if audio and not (self.outputs / audio).is_file():  # deleted in the file manager
            audio = None
        return {"id": row["id"], "role": row["role"], "text": row["text"], "created": row["created"], "audio": audio, "speech_error": row["speech_error"],
                "parts": json.loads(row["parts"]) if row["parts"] else [], "thought": row["thought"], "learned": learned or []}

    def messages(self, character_id: str, limit: int = -1, after: int = 0, before: Optional[int] = None) -> list[dict[str, Any]]:
        """The newest ``limit`` messages, oldest first."""
        rows = self._all("SELECT * FROM messages WHERE character_id = ? AND id > ? AND id < ? ORDER BY id DESC LIMIT ?",
                         character_id, after, before if before is not None else 2**62, limit)
        learned: dict[int, list[str]] = {}
        for m in self._all("SELECT message_id, text FROM memories WHERE character_id = ? AND message_id IS NOT NULL ORDER BY id", character_id):
            learned.setdefault(m["message_id"], []).append(m["text"])
        return [self._message(r, learned.get(r["id"])) for r in reversed(rows)]

    def message(self, character_id: str, message_id: int) -> dict[str, Any]:
        rows = self._all("SELECT * FROM messages WHERE id = ? AND character_id = ?", message_id, character_id)
        if not rows:
            raise NotFound("No such message")
        return self._message(rows[0])

    def count(self, character_id: str) -> int:
        return self._all("SELECT count(*) FROM messages WHERE character_id = ?", character_id)[0][0]

    def last(self, character_id: str) -> Optional[dict[str, Any]]:
        found = self.messages(character_id, 1)
        return found[0] if found else None

    def add_message(self, character_id: str, role: str, text: str, parts: Optional[list[Part]] = None, thought: str = "") -> int:
        self.get(character_id)
        return self._run("INSERT INTO messages (character_id, role, text, parts, thought, created) VALUES (?, ?, ?, ?, ?, ?)",
                         character_id, role, text, json.dumps([p.model_dump() for p in parts], ensure_ascii=False) if parts else None, thought, time.time()).lastrowid

    def set_speech(self, message_id: int, audio: Optional[str], error: Optional[str] = None) -> None:
        self._run("UPDATE messages SET audio = ?, speech_error = ? WHERE id = ?", audio, error, message_id)

    def delete_message(self, character_id: str, message_id: int, forget: bool = False) -> None:
        """``forget``: also what the character learned from it."""
        self.message(character_id, message_id)
        if forget:
            self._run("DELETE FROM memories WHERE character_id = ? AND message_id = ?", character_id, message_id)
        self._delete_audio(self._all("SELECT audio FROM messages WHERE id = ?", message_id))
        self._run("DELETE FROM messages WHERE id = ?", message_id)

    def clear(self, character_id: str, memories: bool = False) -> None:
        """Start over: no messages but the greeting. ``memories``: also forget what the character learned."""
        self._delete_audio(self._all("SELECT audio FROM messages WHERE character_id = ?", character_id))
        self._run("DELETE FROM messages WHERE character_id = ?", character_id)
        if memories:
            self._run("DELETE FROM memories WHERE character_id = ? AND learned = 1", character_id)
        self.set_summary(character_id, "", 0)
        self.greet(character_id)

    def greet(self, character_id: str) -> None:
        """Put the greeting at the start, unless the conversation is under way already."""
        if self._all("SELECT 1 FROM messages WHERE character_id = ? AND role = 'user' LIMIT 1", character_id):
            return
        for message in self.messages(character_id):
            self.delete_message(character_id, message["id"])
        if greeting := self.get(character_id)["greeting"]:
            self.add_message(character_id, "character", greeting)

    # ------------------------------------------------------------------ recordings

    def save_audio(self, character: dict[str, Any], message: dict[str, Any], wav: bytes) -> str:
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

    def memories(self, character_id: str, without: Collection[int] = ()) -> list[dict[str, Any]]:
        """``without``: leaves out what was learned with these messages."""
        rows = self._all("SELECT id, text, learned, created, message_id FROM memories WHERE character_id = ? ORDER BY id", character_id)
        return [{"id": r["id"], "text": r["text"], "learned": bool(r["learned"]), "created": r["created"]} for r in rows if r["message_id"] not in without]

    def add_memory(self, character_id: str, text: str, message_id: Optional[int] = None) -> int:
        """``message_id``: the character's message with which it was learned. Without one, you wrote it."""
        self.get(character_id)
        return self._run("INSERT INTO memories (character_id, text, learned, message_id, created) VALUES (?, ?, ?, ?, ?)",
                         character_id, text, int(message_id is not None), message_id, time.time()).lastrowid

    def set_memory(self, character_id: str, memory_id: int, text: str) -> None:
        if not self._run("UPDATE memories SET text = ? WHERE id = ? AND character_id = ?", text, memory_id, character_id).rowcount:
            raise NotFound("No such memory")

    def delete_memory(self, character_id: str, memory_id: int) -> None:
        if not self._run("DELETE FROM memories WHERE id = ? AND character_id = ?", memory_id, character_id).rowcount:
            raise NotFound("No such memory")

    def summary(self, character_id: str) -> tuple[str, int]:
        """What happened up to a message that is too far back to be read again, and which message that is."""
        row = self._all("SELECT summary, summary_upto FROM characters WHERE id = ?", character_id)
        return (row[0][0], row[0][1]) if row else ("", 0)

    def set_summary(self, character_id: str, text: str, upto: int) -> None:
        self._run("UPDATE characters SET summary = ?, summary_upto = ? WHERE id = ?", text, upto, character_id)
