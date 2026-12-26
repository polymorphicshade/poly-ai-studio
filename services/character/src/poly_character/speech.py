"""How the parts of a reply become speech: the requests for each speech service."""

from __future__ import annotations

import io
import json
import re
import wave
from typing import Any

from .models import Part, Voice

GAP = 0.15  # seconds between two parts at least, because each is recorded by itself

# For Qwen TTS, which takes directions in words. The same as its own emotion controls, which only work for a whole text.
TONES = {"joy": "joyful, happy", "excitement": "excited, enthusiastic", "tenderness": "tender, affectionate", "calm": "calm, relaxed",
         "sadness": "sad, sorrowful", "anger": "angry", "fear": "fearful, scared", "panic": "panicked, frantic", "surprise": "surprised",
         "incredulity": "incredulous, disbelieving", "disgust": "disgusted", "sarcasm": "sarcastic", "nervousness": "nervous, anxious",
         "pride": "proud, triumphant"}
# The same moods as something that shines through another one.
UNDERTONES = {"joy": "happiness", "excitement": "excitement", "tenderness": "tenderness", "calm": "calm", "sadness": "sadness", "anger": "anger",
              "fear": "fear", "panic": "panic", "surprise": "surprise", "incredulity": "disbelief", "disgust": "disgust", "sarcasm": "sarcasm",
              "nervousness": "nervousness", "pride": "pride"}
HINTS = {"slight": "a hint", "moderate": "an undertone", "strong": "a strong undertone"}
DEGREES = {"slight": "slightly ", "moderate": "", "strong": "very ", "extreme": "extremely "}
DELIVERIES = {"whisper": "whispering", "soft": "speaking softly and quietly", "breathy": "with a breathy voice", "loud": "speaking loudly",
              "shouting": "shouting", "crying": "while crying, voice breaking", "laughing": "while laughing",
              "trembling": "with a trembling, shaky voice"}
PACES = {"very_slow": "at a very slow pace", "slow": "at a slow pace", "fast": "at a fast pace", "very_fast": "very fast, rushing the words"}

# Chatterbox has no emotions to choose from, only presets and how much it exaggerates.
CHATTERBOX_PRESETS = {
    "neutral": "neutral", "joy": "happy", "excitement": "excited", "tenderness": "calm", "calm": "calm", "sadness": "sad", "anger": "angry",
    "fear": "nervous", "panic": "nervous", "surprise": "excited", "incredulity": "dramatic", "disgust": "serious", "sarcasm": "playful",
    "nervousness": "nervous", "pride": "dramatic",
}
# The presets' own exaggeration, to scale it (0.5 is an even voice).
EXAGGERATION = {"neutral": 0.5, "happy": 0.65, "excited": 0.9, "playful": 0.8, "sad": 0.4, "calm": 0.3, "serious": 0.55, "nervous": 0.7,
                "angry": 1.1, "dramatic": 1.0}
SCALE = {"slight": 0.5, "moderate": 1.0, "strong": 1.35, "extreme": 1.7}
SHINE = {"slight": 0.15, "moderate": 0.3, "strong": 0.45}  # how far an undertone moves the exaggeration towards its own
LOUDNESS = {"loud": 1.15, "shouting": 1.35, "crying": 1.15, "laughing": 1.15, "soft": 0.85, "breathy": 0.85, "whisper": 0.75}

EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002B00-\U00002BFF\U00002300-\U000023FF\U000E0020-\U000E007F\u200d\ufe0f\u20e3]+")


def spoken(text: str) -> str:
    """Only what can be said out loud: no emojis, stage directions, markup or addresses."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)            # [link](address)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m[1] or m[2], text)
    text = re.sub(r"(?<!\w)\*[^*\n]+\*(?!\w)", _action, text)
    text = EMOJI.sub(" ", text)
    text = re.sub(r"[\[\]<>{}*`#|~^]+", " ", text)                   # square brackets are commands to the speech models
    text = re.sub(r"[ \t]+([,.!?…])", r"\1", re.sub(r"[ \t]+", " ", text))
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    return text if re.search(r"\w", text) else ""


def _action(match: re.Match) -> str:
    """*sighs deeply* goes; *that* in "you ate *that*?" is only stressed and stays."""
    inside = match[0][1:-1].strip()
    alone = not match.string[:match.start()].strip() or match.string[:match.start()].rstrip()[-1:] in ".!?…\n*"
    return " " if alone or len(inside.split()) > 3 else inside


def speakable(parts: list[Part]) -> list[Part]:
    """Only the parts, and of each only the words, that can be said out loud."""
    return [part.model_copy(update={"text": words}) for part in parts if (words := spoken(part.text))]


def qwen_request(voice: Voice, kind: str, parts: list[Part]) -> tuple[str, dict[str, Any]]:
    """One request for the whole reply. ``kind``: what the service's library says the voice is."""
    language = voice.language or "Auto"
    text = "".join(_marked(part, i) for i, part in enumerate(parts))
    if all(part.plain for part in parts) and not voice.description:
        return "/api/qwen-tts/tts/voice", {"json": {"text": text, "voice_id": voice.id, "language": language}}
    if kind == "native":  # these take directions and keep their sound
        return "/api/qwen-tts/tts/control", {"json": {"text": text, "voice_id": voice.id, "language": language, "instruct": voice.description or None}}
    # The others can't be directed. Someone else says it the way it is meant, which is then given the sound of the voice file.
    fields = {"text": text, "voice_id": voice.id, "language": language}
    if voice.description:
        fields["instruct"] = voice.description
    if kind == "designed":  # came from a description itself, so it is its own best performer
        fields["performer_voice_id"] = voice.id
    return "/api/qwen-tts/tts/styled-clone", {"files": _form(**fields)}


def _marked(part: Part, index: int) -> str:
    """With Qwen TTS's marks for pauses and for how a passage is said."""
    how = []
    if tone := TONES.get(part.emotion):
        words = DEGREES[part.intensity] + tone
        how.append(f"in {'an' if words[0] in 'aeiou' else 'a'} {words} tone")
    if undertone := UNDERTONES.get(part.undertone):
        how.append(f"with {HINTS[part.undertone_intensity]} of {undertone}")
    how += [words for words in (DELIVERIES.get(part.delivery), PACES.get(part.pace)) if words]
    style = " ".join(filter(None, (f"Speak {', '.join(how)}." if how else "", re.sub(r"[\[\]\s]+", " ", part.direction).strip())))
    pause = _pause(part, index)
    return (f"[pause {round(pause * 1000)}ms]" if pause else "") + (f"[style: {style}]{part.text}[/style]" if style else part.text)


def _pause(part: Part, index: int) -> float:
    """A reply starts at once; the pause before it has already passed while it was made."""
    return max(GAP, part.pause) if index else 0.0


def chatterbox_requests(voice: Voice, parts: list[Part]) -> list[tuple[float, str, dict[str, Any]]]:
    """One request for each part, with the seconds of silence before it, because its settings are for a whole text."""
    return [(_pause(part, i), *_chatterbox(voice, part)) for i, part in enumerate(parts)]


def _chatterbox(voice: Voice, part: Part) -> tuple[str, dict[str, Any]]:
    preset = CHATTERBOX_PRESETS[part.emotion]
    even = EXAGGERATION["neutral"]
    level = even + (EXAGGERATION[preset] - even) * SCALE[part.intensity]
    if part.undertone != "neutral":
        other = CHATTERBOX_PRESETS[part.undertone]
        level += (EXAGGERATION[other] - level) * SHINE[part.undertone_intensity]
        if part.emotion == "neutral":  # it has the voice to itself
            preset = other
    level *= LOUDNESS.get(part.delivery, 1.0)
    fields = {"text": part.text, "voice_id": voice.id, "preset": preset, "generation": json.dumps({"exaggeration": round(min(1.6, max(0.25, level)), 2)})}
    language = voice.language or "en"
    if language.lower() in ("en", "english"):  # the English model follows the exaggeration best
        return "/api/chatterbox/tts/original", {"files": _form(**fields)}
    return "/api/chatterbox/tts/multilingual", {"files": _form(**fields, language=language)}


def join_wavs(clips: list[tuple[float, bytes]]) -> bytes:
    """One recording out of several from the same model, each after so many seconds of silence."""
    out = io.BytesIO()
    with wave.open(out, "wb") as joined:
        for i, (pause, clip) in enumerate(clips):
            with wave.open(io.BytesIO(clip)) as part:
                if i == 0:
                    joined.setparams(part.getparams())
                elif part.getparams()[:3] != joined.getparams()[:3]:
                    raise wave.Error("the recordings have different formats")
                size = part.getnchannels() * part.getsampwidth()
                joined.writeframes(b"\0" * (round(pause * part.getframerate()) * size))
                joined.writeframes(part.readframes(part.getnframes()))
    return out.getvalue()


def _form(**fields: str) -> dict[str, tuple[None, str]]:
    """Multipart, which both services take everywhere."""
    return {k: (None, v) for k, v in fields.items()}
