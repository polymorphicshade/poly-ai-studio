"""Links from one page to another: [[Page]], [[Page#Heading]], [[Page|other words]] and [other words](Page%20name.md)."""

from __future__ import annotations

import re
from collections.abc import Callable
from urllib.parse import quote, unquote

WIKI = re.compile(r"\[\[([^\[\]|#\\\n]+)((?:#[^\[\]|\\\n]*)?(?:\\?\|[^\[\]\n]*)?)\]\]")  # \|: in a table
MARKDOWN = re.compile(r"\]\((<[^<>\n]+>|[^\s()<>]+)((?:[ \t]+\"[^\"\n]*\")?)\)")
# Code blocks and code spans: what looks like a link there is none.
CODE = re.compile(r"(?:^|\n)[ \t]*(`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:\n[ \t]*\1[`~]*[ \t]*(?=\n|$)|$)|(`+)(?!`)[^\n]*?[^`\n]\2(?!`)")


def same(name: str) -> str:
    """What two spellings of a page's name have in common."""
    return " ".join(name.split()).casefold()


def _target(address: str) -> tuple[str, str] | None:
    """The page that an address stands for, and the heading in it."""
    path, sign, heading = address.strip("<>").partition("#")
    path = unquote(path).removeprefix("./")
    if "/" in path or ":" in path or not path.lower().endswith(".md"):
        return None
    return path[:-3], sign + heading


def _outside_code(text: str, change: Callable[[str], str]) -> str:
    out, at = [], 0
    for code in CODE.finditer(text):
        out += [change(text[at:code.start()]), code[0]]
        at = code.end()
    return "".join([*out, change(text[at:])])


def links(text: str) -> list[str]:
    """The pages that a text links to, as it calls them. Each once."""
    found: dict[str, str] = {}

    def look(part: str) -> str:
        for m in WIKI.finditer(part):
            found.setdefault(same(m[1]), m[1].strip())
        for m in MARKDOWN.finditer(part):
            if target := _target(m[1]):
                found.setdefault(same(target[0]), target[0])
        return part

    _outside_code(text, look)
    return list(found.values())


def renamed(text: str, old: str, new: str) -> str:
    """The text, with its links to ``old`` leading to ``new``."""

    def wiki(m: re.Match) -> str:
        return f"[[{new}{m[2]}]]" if same(m[1]) == same(old) else m[0]

    def markdown(m: re.Match) -> str:
        target = _target(m[1])
        if target is None or same(target[0]) != same(old):
            return m[0]
        return f"]({quote(new, safe='')}.md{quote(target[1], safe='#%')}{m[2]})"

    return _outside_code(text, lambda part: MARKDOWN.sub(markdown, WIKI.sub(wiki, part)))
