"""Assistants, what they remember, and their chats, in one SQLite file. Pictures and recordings are files, and attachments are in Qwen Chat.

The messages of a chat form a tree, as in Qwen Chat. Editing a message or asking for another reply adds another child to the same parent, so
the old version and everything after it stay. The chat remembers its newest message (its leaf), and the conversation is the path from there back
to the first message.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from poly_character.files import delete_recordings, save_recording
from poly_character.models import Manner, Voice

from .models import Profile

SCHEMA = """
CREATE TABLE IF NOT EXISTS assistants (id TEXT PRIMARY KEY, profile TEXT NOT NULL, avatar INTEGER, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, assistant_id TEXT NOT NULL REFERENCES assistants(id) ON DELETE CASCADE, title TEXT NOT NULL, leaf_id INTEGER,
    created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_of ON chats(assistant_id, updated);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE, parent_id INTEGER,
    role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', reasoning TEXT NOT NULL DEFAULT '', steps TEXT NOT NULL DEFAULT '[]',
    attachments TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'done', error TEXT, stats TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '', mood TEXT, audio TEXT, recorded REAL, voice TEXT, speech_error TEXT, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_in ON messages(chat_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT, assistant_id TEXT NOT NULL REFERENCES assistants(id) ON DELETE CASCADE, text TEXT NOT NULL,
    learned INTEGER NOT NULL DEFAULT 0, message_id INTEGER REFERENCES messages(id) ON DELETE SET NULL, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS memories_of ON memories(assistant_id, id);
CREATE INDEX IF NOT EXISTS memories_from ON memories(message_id);
-- Attachments that no message has any more, and that Qwen Chat still has to delete.
CREATE TABLE IF NOT EXISTS trash (file_id TEXT PRIMARY KEY);
"""
UNTITLED = "New chat"


class NotFound(LookupError):
    pass


class Store:
    def __init__(self, data_dir: Path, outputs_dir: Path):
        self.avatars, self.outputs = data_dir / "avatars", outputs_dir
        self.avatars.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(data_dir / "assistants.db", check_same_thread=False, isolation_level=None)
        self._db.row_factory = sqlite3.Row
        self._db.create_function("fold", 1, str.casefold, deterministic=True)
        self._db.execute("PRAGMA journal_mode = WAL")
        self._db.execute("PRAGMA foreign_keys = ON")
        self._db.executescript(SCHEMA)
        # Replies that were being written when the service last stopped.
        self._run("UPDATE messages SET status = 'stopped' WHERE status = 'running'")

    def close(self) -> None:
        self._db.close()

    def _run(self, sql: str, *values: Any) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        with self._lock:
            self._db.execute("BEGIN")
            try:
                yield
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    # ------------------------------------------------------------------ assistants

    def list(self) -> list[dict[str, Any]]:
        """The one last talked to first."""
        rows = self._run("SELECT a.*, coalesce((SELECT max(updated) FROM chats WHERE assistant_id = a.id), a.created) AS active FROM assistants a ORDER BY active DESC")
        return [_assistant(r) for r in rows]

    def get(self, assistant_id: str) -> dict[str, Any]:
        rows = self._run("SELECT * FROM assistants WHERE id = ?", assistant_id)
        if not rows:
            raise NotFound("No such assistant")
        return _assistant(rows[0])

    def create(self, profile: Profile) -> dict[str, Any]:
        assistant_id, now = uuid.uuid4().hex[:12], time.time()
        self._run("INSERT INTO assistants (id, profile, created, updated) VALUES (?, ?, ?, ?)", assistant_id, profile.model_dump_json(), now, now)
        return self.get(assistant_id)

    def update(self, assistant_id: str, profile: Profile) -> dict[str, Any]:
        self.get(assistant_id)
        self._run("UPDATE assistants SET profile = ?, updated = ? WHERE id = ?", profile.model_dump_json(), time.time(), assistant_id)
        return self.get(assistant_id)

    def delete(self, assistant_id: str) -> None:
        self.get(assistant_id)
        for chat in self.chats(assistant_id):
            self.delete_chat(chat["id"])
        self._run("DELETE FROM assistants WHERE id = ?", assistant_id)
        self.avatar_file(assistant_id).unlink(missing_ok=True)

    def avatar_file(self, assistant_id: str) -> Path:
        return self.avatars / f"{assistant_id}.webp"

    def set_avatar(self, assistant_id: str, picture: Optional[bytes]) -> dict[str, Any]:
        """``avatar`` is the time of the picture, so that a browser notices a new one."""
        self.get(assistant_id)
        if picture is None:
            self.avatar_file(assistant_id).unlink(missing_ok=True)
        else:
            self.avatar_file(assistant_id).write_bytes(picture)
        self._run("UPDATE assistants SET avatar = ? WHERE id = ?", None if picture is None else time.time_ns() // 1_000_000, assistant_id)
        return self.get(assistant_id)

    # ------------------------------------------------------------------ memory

    def memories(self, assistant_id: str) -> list[dict[str, Any]]:
        """``chat_id``: where it was learned, as long as that is still there."""
        rows = self._run("SELECT m.*, s.chat_id FROM memories m LEFT JOIN messages s ON s.id = m.message_id WHERE m.assistant_id = ? ORDER BY m.id", assistant_id)
        return [dict(r) | {"learned": bool(r["learned"])} for r in rows]

    def add_memory(self, assistant_id: str, text: str, message_id: Optional[int] = None, learned: bool = False) -> dict[str, Any]:
        """``message_id``: the reply with which the assistant noted it."""
        self.get(assistant_id)
        (row,) = self._run("INSERT INTO memories (assistant_id, text, learned, message_id, created) VALUES (?, ?, ?, ?, ?) RETURNING id",
                           assistant_id, text, int(learned or message_id is not None), message_id, time.time())
        return self._memory(assistant_id, row["id"])

    def _memory(self, assistant_id: str, memory_id: int) -> dict[str, Any]:
        found = next((m for m in self.memories(assistant_id) if m["id"] == memory_id), None)
        if not found:
            raise NotFound("No such memory")
        return found

    def set_memory(self, assistant_id: str, memory_id: int, text: str) -> dict[str, Any]:
        self._memory(assistant_id, memory_id)
        self._run("UPDATE memories SET text = ? WHERE id = ?", text, memory_id)
        return self._memory(assistant_id, memory_id)

    def delete_memory(self, assistant_id: str, memory_id: int) -> None:
        self._memory(assistant_id, memory_id)
        self._run("DELETE FROM memories WHERE id = ?", memory_id)

    # ------------------------------------------------------------------ chats

    def chats(self, assistant_id: Optional[str] = None) -> list[dict[str, Any]]:
        return [_chat(r) for r in self._run("SELECT * FROM chats WHERE ?1 IS NULL OR assistant_id = ?1 ORDER BY updated DESC", assistant_id)]

    def chat(self, chat_id: str) -> dict[str, Any]:
        rows = self._run("SELECT * FROM chats WHERE id = ?", chat_id)
        if not rows:
            raise NotFound("No such chat")
        return _chat(rows[0])

    def add_chat(self, assistant_id: str, title: str = "") -> dict[str, Any]:
        greeting = self.get(assistant_id)["greeting"]
        chat_id, now = uuid.uuid4().hex[:12], time.time()
        self._run("INSERT INTO chats (id, assistant_id, title, created, updated) VALUES (?, ?, ?, ?, ?)", chat_id, assistant_id, title.strip() or UNTITLED, now, now)
        if greeting:
            self.add_message(chat_id, "assistant", greeting)
        return self.chat(chat_id)

    def rename_chat(self, chat_id: str, title: str) -> None:
        self._run("UPDATE chats SET title = ? WHERE id = ?", title.strip() or UNTITLED, chat_id)

    def delete_chat(self, chat_id: str) -> None:
        """What was learned in it stays."""
        messages = self.all_messages(chat_id)
        delete_recordings(self.outputs, [m["audio"] for m in messages if m["audio"]])
        self._run("DELETE FROM chats WHERE id = ?", chat_id)
        used = {a["id"] for r in self._run("SELECT attachments FROM messages WHERE attachments != '[]'") for a in json.loads(r["attachments"])}
        for file_id in {a["id"] for m in messages for a in m["attachments"]} - used:
            self._run("INSERT OR IGNORE INTO trash VALUES (?)", file_id)

    def trash(self) -> list[str]:
        return [r["file_id"] for r in self._run("SELECT file_id FROM trash")]

    def take_out(self, file_id: str) -> None:
        """Of the trash: it is deleted, or used again."""
        self._run("DELETE FROM trash WHERE file_id = ?", file_id)

    def search(self, query: str, assistant_id: Optional[str] = None) -> list[dict[str, Any]]:
        """The chats with every word of the query in their title or in one of their messages, with that message."""
        words = query.casefold().split()
        chats = self.chats(assistant_id)
        if not words:
            return chats
        found: dict[str, dict[str, Any]] = {}
        where = " AND ".join(["instr(fold(content), ?)"] * len(words))
        for row in self._run(f"SELECT id, chat_id, content FROM messages WHERE {where} ORDER BY id DESC", *words):
            found.setdefault(row["chat_id"], {"message_id": row["id"], "snippet": _snippet(row["content"], words[0])})
        return [c | {"match": found.get(c["id"])} for c in chats if c["id"] in found or all(w in c["title"].casefold() for w in words)]

    # ------------------------------------------------------------------ messages

    def all_messages(self, chat_id: str) -> list[dict[str, Any]]:
        """Every version of every message, oldest first."""
        learned: dict[int, list[str]] = {}
        for r in self._run("SELECT message_id, text FROM memories WHERE message_id IN (SELECT id FROM messages WHERE chat_id = ?) ORDER BY id", chat_id):
            learned.setdefault(r["message_id"], []).append(r["text"])
        messages = [_message(r) for r in self._run("SELECT * FROM messages WHERE chat_id = ? ORDER BY id", chat_id)]
        children: dict[Optional[int], list[int]] = {}
        for m in messages:
            children.setdefault(m["parent_id"], []).append(m["id"])
        return [m | {"versions": children[m["parent_id"]], "learned": learned.get(m["id"], [])} for m in messages]

    def messages(self, chat_id: str) -> list[dict[str, Any]]:
        """The conversation: one version of each message, first to last."""
        rows = self._run("SELECT leaf_id FROM chats WHERE id = ?", chat_id)
        by_id, at, path = {m["id"]: m for m in self.all_messages(chat_id)}, rows[0]["leaf_id"] if rows else None, []
        while at in by_id:
            path.append(by_id[at])
            at = by_id[at]["parent_id"]
        return path[::-1]

    def message(self, chat_id: str, message_id: int) -> dict[str, Any]:
        found = next((m for m in self.all_messages(chat_id) if m["id"] == message_id), None)
        if not found:
            raise NotFound("No such message in this chat")
        return found

    def add_message(self, chat_id: str, role: str, content: str = "", attachments: Optional[list[dict]] = None, status: str = "done",
                    summary: str = "") -> dict[str, Any]:
        """Continues the conversation."""
        now = time.time()
        with self._transaction():
            (row,) = self._run("INSERT INTO messages (chat_id, parent_id, role, content, attachments, status, summary, created) "
                               "VALUES (?1, (SELECT leaf_id FROM chats WHERE id = ?1), ?2, ?3, ?4, ?5, ?6, ?7) RETURNING id",
                               chat_id, role, content, json.dumps(attachments or []), status, summary, now)
            self._run("UPDATE chats SET updated = ?, leaf_id = ? WHERE id = ?", now, row["id"], chat_id)
        return self.message(chat_id, row["id"])

    def finish_message(self, message: dict[str, Any]) -> None:
        self._run("UPDATE messages SET content = ?, reasoning = ?, steps = ?, status = ?, error = ?, stats = ? WHERE id = ?",
                  message["content"], message["reasoning"], json.dumps(message["steps"]), message["status"], message["error"],
                  json.dumps(message["stats"]), message["id"])

    def set_summary(self, message_id: int, summary: str) -> None:
        """What was said before this message, for when that no longer fits in the model's context."""
        self._run("UPDATE messages SET summary = ? WHERE id = ?", summary, message_id)

    def set_mood(self, message_id: int, mood: Manner) -> None:
        """How it is meant to sound."""
        self._run("UPDATE messages SET mood = ? WHERE id = ?", mood.model_dump_json(), message_id)

    def set_recording(self, assistant: dict[str, Any], message: dict[str, Any], wav: bytes, voice: Voice, mood: Manner, words: str) -> None:
        """In place of the one there is, with how it was made."""
        self.message(message["chat_id"], message["id"])  # it may have been deleted in the meantime
        audio = save_recording(self.outputs, assistant, message["id"], words, wav)
        delete_recordings(self.outputs, [message["audio"]] if message["audio"] and message["audio"] != audio else [])
        self._run("UPDATE messages SET audio = ?, recorded = ?, voice = ?, mood = ?, speech_error = NULL WHERE id = ?",
                  audio, time.time(), voice.model_dump_json(), mood.model_dump_json(), message["id"])

    def set_speech_error(self, message_id: int, error: str) -> None:
        self._run("UPDATE messages SET speech_error = ? WHERE id = ?", error, message_id)

    def rewind(self, chat_id: str, message: dict[str, Any]) -> None:
        """Goes back to just before a message, so that the next one becomes another version of it. What the assistant learned from there on is
        forgotten, or else it would know what you took back. A reply without any text is deleted."""
        path = self.messages(chat_id)
        gone = [m["id"] for m in path[next((i for i, m in enumerate(path) if m["id"] == message["id"]), len(path)):]]
        with self._transaction():
            self._run(f"DELETE FROM memories WHERE message_id IN ({', '.join('?' * len(gone))})", *gone)
            self._run("UPDATE chats SET leaf_id = ? WHERE id = ?", message["parent_id"], chat_id)
            if message["role"] == "assistant" and not message["content"]:
                self._run("DELETE FROM messages WHERE id = ?", message["id"])

    def show_version(self, chat_id: str, message_id: int) -> None:
        """Makes the conversation go through this message, and on to the newest messages after it."""
        after = {m["parent_id"]: m["id"] for m in self.all_messages(chat_id)}
        while message_id in after:
            message_id = after[message_id]
        self._run("UPDATE chats SET leaf_id = ? WHERE id = ?", message_id, chat_id)


def _assistant(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], **Profile(**json.loads(row["profile"])).model_dump(), "avatar": row["avatar"], "created": row["created"], "updated": row["updated"]}


def _chat(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys() if k != "leaf_id"}


def _message(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row) | {k: json.loads(row[k] or "null") for k in ("attachments", "stats", "steps", "mood", "voice")}


def _snippet(text: str, word: str) -> str:
    """The text around a word, on one line."""
    text = re.sub(r"\s+", " ", text)
    found = re.search(re.escape(word), text, re.IGNORECASE)
    start = max(0, (found.start() if found else 0) - 30)
    return ("…" if start else "") + text[start:start + 110].strip() + ("…" if start + 110 < len(text) else "")


def title_from(text: str, attachments: list[dict]) -> str:
    """A chat's title: the start of its first message."""
    line = re.sub(r"\s+", " ", text).strip() or (attachments[0]["name"] if attachments else UNTITLED)
    return line if len(line) <= 60 else line[:60].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
