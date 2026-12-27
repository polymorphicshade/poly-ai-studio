"""Chats as files: Markdown to read, JSON with everything."""

from __future__ import annotations

import re
import time
from typing import Any


def as_markdown(chat: dict[str, Any], assistant: dict[str, Any], messages: list[dict[str, Any]]) -> str:
    """The conversation as it is shown, without the model's thoughts."""
    out = [f"# {' '.join(chat['title'].split())}", f"*{time.strftime('%Y-%m-%d %H:%M', time.localtime(chat['created']))}*"]
    for m in messages:
        out.append("## You" if m["role"] == "user" else f"## {assistant['name']}")
        out += [f"*Attached: {a['name']}*" for a in m["attachments"]]
        for step in m["steps"]:
            out += [step["content"]] if step["content"] else []
            out.append("\n".join(f"> {c['name']}: {' '.join(c['arguments'].split())}{' (failed)' if c['error'] else ''}" for c in step["calls"]))
        if m["content"]:
            out.append(m["content"].strip())
        if m["status"] in ("stopped", "error"):
            out.append("*(Stopped)*" if m["status"] == "stopped" else f"*(Failed: {' '.join((m['error'] or '').split())})*")
    return "\n\n".join(out) + "\n"


def file_name(chat: dict[str, Any], extension: str) -> str:
    name = re.sub(r'[\x00-\x1f<>:"/\\|?*]+', " ", chat["title"])
    return f"{' '.join(name.split())[:80].strip(' .') or 'chat'}.{extension}"
