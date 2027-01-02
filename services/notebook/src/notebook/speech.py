"""Speech to text: asked from Chatterbox or Qwen TTS through AI Studio's gateway, and put in order without a model."""

from __future__ import annotations

import re
from typing import Any

import httpx

ENGINES = {"chatterbox": "Chatterbox", "qwen-tts": "Qwen TTS"}

# What people say while they look for the next word. Only sounds that aren't a word in any of the languages.
SOUNDS = r"(?i:u+h+|u+h+m+|u+mm+|e+rm+|e+hm+|ä+h+m*|ö+h+m*|e+uh+|h+mm+|mm+|mhm+)"
# These are words elsewhere: um is "at" in German and "a" in Portuguese, and er is "he" in German. ER is a part of a hospital.
ENGLISH = r"[Uu]m|[Ee]r"
ENGLISH_WORDS = {"the", "and", "is", "to", "of", "that", "it", "you", "this", "for", "we", "i'm", "it's", "what", "with", "have", "my", "so", "but", "not"}
# Said twice, these mean something: "very very", "no, no", "had had", "that that".
TWICE = {"very", "really", "so", "no", "yes", "yeah", "bye", "ha", "had", "that", "much", "many", "long", "far", "again", "never", "sehr", "ja", "nein", "viel", "muy", "très", "vous", "nous", "ok", "okay"}


class SpeechError(Exception):
    """It didn't work. The message is for people."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _is_english(text: str, language: str) -> bool:
    if language and language.lower() != "auto":
        return language.lower() in ("en", "english")
    words = re.findall(r"[^\W\d_]+(?:['’][^\W\d_]+)?", text.lower().replace("’", "'"))
    return sum(w in ENGLISH_WORDS for w in words) * 8 >= len(words)


def tidied(text: str, language: str = "") -> str:
    """Without um and uh, and without words that were said again and again. Nothing else is changed: the words stay those of the person."""
    sounds = f"{SOUNDS}|{ENGLISH}" if _is_english(text, language) else SOUNDS
    sound = rf"(?:(?<=\s)|(?<=^)|(?<=[\"“(]))(?:{sounds})(?![\w'’-])"
    lines = []
    for line in text.split("\n"):
        starts = re.match(r"\s*[,.;:!?]", line)  # with a mark that was there before
        line = re.sub(rf",\s*{sound}\s*,", "", line)               # "was, uh, thinking": both commas were only there for the sound
        # Else the comma or the dots after it go with it. At the end of a sentence, its mark stays. \0 is where the next word has to be a capital one.
        line = re.sub(rf"{sound}(?:\s*(?:,|\.{{2,}}|…|-+|–)+)?\s*", lambda m: "\0" if m[0][0].isupper() else "", line)
        line = re.sub(r"\0+([^\W\d_]?)", lambda m: m[1].upper(), line)
        line = re.sub(r"(?i)\b([^\W\d_]+(?:['’][^\W\d_]+)?)((?:,?\s+\1\b)+)(?!['’-])", lambda m: m[0] if m[1].lower() in TWICE else m[1], line)
        line = re.sub(r",(?=\s*[.!?](?:\s|$))", "", line)          # "I think, uh." became "I think,."
        line = re.sub(r"(?<=[.!?])\s+[,.](?=\s|$)", "", line)      # a sentence that was only a sound
        line = re.sub(r"(?<=\w)\s+([,.!?;:])(?=\s|$)", r"\1", line)
        line = re.sub(r"[ \t]{2,}", " ", line).strip()
        lines.append(line if starts else re.sub(r"^[\s,.;:!?]+", "", line))
    return "\n".join(lines).strip()


class Speech:
    def __init__(self, gateway_url: str, transport: Any = None):
        # A first request downloads and loads a model, so only connecting has a limit.
        self.client = httpx.AsyncClient(base_url=gateway_url, transport=transport, timeout=httpx.Timeout(None, connect=5.0), trust_env=False)

    async def close(self) -> None:
        await self.client.aclose()

    async def _ask(self, who: str, method: str, path: str, **options: Any) -> Any:
        try:
            response = await self.client.request(method, path, **options)
            if response.is_success:
                return response.json()
        except httpx.ConnectError as e:
            raise SpeechError("AI Studio's gateway can't be reached", 503) from e
        except httpx.HTTPError as e:
            raise SpeechError(f"{who} stopped answering: {e or type(e).__name__}") from e
        except ValueError as e:
            raise SpeechError(f"{who} gave an answer that can't be read") from e
        try:
            said = response.json()["detail"]
        except (ValueError, KeyError, TypeError):
            said = f"{response.status_code} {response.reason_phrase}"
        raise SpeechError(f"{who}: {said}", response.status_code)

    async def transcribe(self, name: str, audio: bytes) -> tuple[str, str]:
        """The text, and its language if the service says it. With the service that is loaded already, if one is, because the other would have to load first."""
        rows = (await self._ask("AI Studio", "GET", "/api/status"))["services"]
        running = {r["id"]: r for r in rows if r["id"] in ENGINES and r["state"] != "offline"}
        if not running:
            raise SpeechError("Speech to text needs Chatterbox or Qwen TTS, and neither is running", 503)
        engine = min(running, key=lambda i: (not running[i].get("loaded"), list(ENGINES).index(i)))
        answer = await self._ask(ENGINES[engine], "POST", f"/api/{engine}/transcribe", files={"audio": (name, audio)})
        if not isinstance(answer, dict):
            raise SpeechError(f"{ENGINES[engine]} gave an answer that can't be read")
        language = str(answer.get("language") or "")
        return str(answer.get("text") or "").strip(), "" if language.lower() == "auto" else language
