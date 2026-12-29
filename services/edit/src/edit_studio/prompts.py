"""What the model is told besides the words of the user, and how the chat model is asked to word them better."""

from __future__ import annotations

import html
import re

# Bernini was trained with these in front of every instruction, without a space in between.
WITH_VIDEO = "You are a helpful assistant specialized in video editing."
WITH_PICTURES = "You are a helpful assistant specialized in video editing with reference."
# Wan's own list of what isn't wanted. It works best as it is.
NEGATIVE = ("色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，画得不好的脸部，"
            "畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，杂乱的背景，三条腿，背景人很多，倒着走")

IMPROVE = """You word instructions for a model that edits videos. You see {frames} frames of the video{pictures}, and what the user wants.
Write the instruction in English, in one paragraph of two to four sentences, without a heading, a list or quotation marks:
- First what changes: which person or thing, where it is in the picture, and what it looks like afterwards: colours, materials, light, and how it moves. If the user is vague, decide on something specific that fits the video.
- Then what stays as it is, by name: for example the person's face, the background, the camera movement.
- Use "Replace … with …", "Add …", "Remove …", "Change …" or "Convert the video to …", whichever fits.{more}
Keep to what the user wants. Add no other changes. If something is to be removed, say what is seen in its place.
Answer with the instruction only."""


def clean(text: str) -> str:
    try:
        import ftfy

        text = ftfy.fix_text(text)
    except ImportError:  # only the model needs it, and it brings it along
        pass
    return re.sub(r"\s+", " ", html.unescape(html.unescape(text))).strip()


def for_model(prompt: str, pictures: int) -> str:
    return (WITH_PICTURES if pictures else WITH_VIDEO) + clean(prompt)


def for_chat(frames: int, pictures: int) -> str:
    if not pictures:
        return IMPROVE.format(frames=frames, pictures="", more="")
    several = f"{pictures} pictures" if pictures > 1 else "a picture"
    return IMPROVE.format(frames=frames, pictures=f", then {several} to go by",
                          more="\n- Say what is taken from which picture, and describe it: \"the red coat from picture 1\". Only take what the user asks for.")
