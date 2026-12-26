import importlib.util
import io
import json
import sys
import wave
from pathlib import Path
from typing import get_args

import pytest
from conftest import wav

from poly_character.models import Emotion, Part, Voice
from poly_character.speech import (CHATTERBOX_PRESETS, DELIVERIES, EXAGGERATION, PACES, TONES, UNDERTONES, chatterbox_requests, join_wavs,
                                   qwen_request, spoken)
from poly_character.temperament import tint


@pytest.mark.parametrize("text, said", [
    ("Oh, great. 🙄 Really?", "Oh, great. Really?"),
    ("*rolls her eyes* Sure.", "Sure."),
    ("Sure. *sighs*", "Sure."),
    ("You ate *that*?", "You ate that?"),
    ("**No** way, see [this](https://x.y/z) or https://a.b", "No way, see this or"),
    ("[laugh] 3 * 4 is 12", "laugh 3 4 is 12"),
    ("One.\n\nTwo.", "One.\nTwo."),
    ("👍", ""),
    ("*shrugs*", ""),
    ("こんにちは！", "こんにちは！"),
])
def test_what_is_said_out_loud(text, said):
    assert spoken(text) == said


SARCASTIC = Part(text="Oh, wow.", emotion="sarcasm", intensity="strong", pace="slow", direction="Stress [wow]")
SOFT = Part(text="But thanks.", emotion="tenderness", pause=0.8)


def ask(kind, *parts, **voice):
    path, options = qwen_request(Voice(engine="qwen-tts", id="v", **voice), kind, list(parts))
    return path.rpartition("/")[2], options.get("json") or {k: v for k, (_, v) in options["files"].items()}


def test_each_part_is_said_in_its_own_way():
    path, sent = ask("native", SARCASTIC, SOFT, Part(text="Bye."), description="Tired and husky")
    assert path == "control" and sent["instruct"] == "Tired and husky"
    assert sent["text"] == ("[style: Speak in a very sarcastic tone, at a slow pace. Stress wow]Oh, wow.[/style]"
                            "[pause 800ms][style: Speak in a tender, affectionate tone.]But thanks.[/style][pause 150ms]Bye.")


def test_a_voice_file_with_a_description():
    path, sent = ask("cloned", SARCASTIC, description="Gets quiet when angry.", language="English")
    assert path == "styled-clone" and "sarcastic" in sent["text"] and sent["instruct"] == "Gets quiet when angry." and sent["language"] == "English"
    assert "performer_voice_id" not in sent
    even = Part(text="Hi.", pause=2)
    assert ask("cloned", even, description="Irish accent")[0] == "styled-clone"  # the description counts in every mood
    assert ask("cloned", Part(text="Hi.", direction="Warmly"))[0] == "styled-clone"
    assert ask("designed", SARCASTIC)[1]["performer_voice_id"] == "v"
    assert ask("cloned", even) == ("voice", {"text": "Hi.", "voice_id": "v", "language": "Auto"})  # nothing to act out, and no wait at the start


def test_qwen_tts_understands_the_marks():
    """Its own parser, which needs nothing but pydantic."""
    folder = Path(__file__).parents[2] / "qwen-tts" / "src" / "poly_tts"
    spec = importlib.util.spec_from_file_location("qwen_controls", folder / "controls.py")
    controls = importlib.util.module_from_spec(spec)
    sys.modules["qwen_controls"] = controls
    spec.loader.exec_module(controls)
    segments = controls.parse_markup(ask("native", SARCASTIC, SOFT)[1]["text"])
    assert [(s.text, s.pause) for s in segments] == [("Oh, wow.", 0), ("", 0.8), ("But thanks.", 0)] and "sarcastic" in segments[0].style
    # The words for each mood are the ones it uses itself.
    for own, theirs in ((TONES, "EMOTION_PHRASES"), (DELIVERIES, "DELIVERY_PHRASES"), (PACES, "PACE_PHRASES")):
        assert own == {k: v for k, v in getattr(controls, theirs).items() if k != "neutral"}


def test_chatterbox_gets_the_nearest_preset():
    voice = Voice(engine="chatterbox", id="v")
    sent = [(pause, path.rpartition("/")[2], {k: v for k, (_, v) in options["files"].items()}) for pause, path, options in chatterbox_requests(
        voice, [Part(text="Get out.", emotion="anger", intensity="slight", pause=1), Part(text="OUT!", emotion="anger", intensity="extreme", delivery="shouting", pause=0.7)])]
    assert [(pause, path, s["preset"], json.loads(s["generation"])["exaggeration"]) for pause, path, s in sent] == [
        (0, "original", "angry", 0.8), (0.7, "original", "angry", 1.6)]
    [(_, path, options)] = chatterbox_requests(Voice(engine="chatterbox", id="v", language="fr"), [Part(text="Bof.", emotion="sadness")])
    assert path.endswith("/tts/multilingual") and options["files"]["language"] == (None, "fr") and options["files"]["preset"] == (None, "sad")


def test_recordings_become_one():
    with wave.open(io.BytesIO(join_wavs([(0, wav(0.5)), (0.25, wav(0.5))]))) as joined:
        assert joined.getnframes() / joined.getframerate() == 1.25
        frames = joined.readframes(joined.getnframes())
    assert frames[24000:36000] == b"\0" * 12000 and frames[-2:] == b"\1\0"
    with pytest.raises(wave.Error):
        join_wavs([(0, wav(0.1)), (0, wav(0.1, 16000))])


def test_every_mood_has_a_preset():
    assert set(CHATTERBOX_PRESETS) == set(get_args(Emotion)) and set(CHATTERBOX_PRESETS.values()) <= set(EXAGGERATION)
    assert set(UNDERTONES) == set(TONES) == set(get_args(Emotion)) - {"neutral"}


@pytest.mark.parametrize("emotion, intensity, temperament, undertone", [
    ("excitement", "moderate", {"sarcasm": 80}, ("sarcasm", "moderate")),
    ("excitement", "extreme", {"sarcasm": 80}, ("sarcasm", "slight")),    # a strong moment covers more of it
    ("excitement", "slight", {"sarcasm": 80}, ("sarcasm", "strong")),
    ("neutral", "extreme", {"sarcasm": 30}, ("sarcasm", "slight")),       # nothing covers it
    ("sarcasm", "moderate", {"sarcasm": 80, "pride": 40}, ("pride", "slight")),
    ("sarcasm", "moderate", {"sarcasm": 80}, ("neutral", "slight")),      # it is what it is anyway
    ("anger", "extreme", {"calm": 30}, ("neutral", "slight")),            # too little to hear
    ("joy", "slight", {}, ("neutral", "slight")),
])
def test_the_temperament_shines_through(emotion, intensity, temperament, undertone):
    part = tint(Part(text="Wow", emotion=emotion, intensity=intensity), temperament)
    assert (part.undertone, part.undertone_intensity) == undertone and (part.emotion, part.intensity) == (emotion, intensity)


def test_an_undertone_in_the_voice():
    hint = {"undertone": "sarcasm", "undertone_intensity": "slight"}
    assert ask("native", Part(text="Wow!", emotion="excitement", **hint))[1]["text"] == "[style: Speak in an excited, enthusiastic tone, with a hint of sarcasm.]Wow![/style]"
    assert ask("cloned", Part(text="Hm.", **hint)) == ("styled-clone", {"text": "[style: Speak with a hint of sarcasm.]Hm.[/style]", "voice_id": "v", "language": "Auto"})

    def chatterbox(**how):
        [(_, _, options)] = chatterbox_requests(Voice(engine="chatterbox", id="v"), [Part(text="Hm.", **how)])
        return options["files"]["preset"][1], json.loads(options["files"]["generation"][1])["exaggeration"]
    assert chatterbox(emotion="calm") == ("calm", 0.3) and chatterbox(emotion="calm", undertone="anger", undertone_intensity="strong") == ("calm", 0.66)
    assert chatterbox() == ("neutral", 0.5) and chatterbox(**hint) == ("playful", 0.55)
