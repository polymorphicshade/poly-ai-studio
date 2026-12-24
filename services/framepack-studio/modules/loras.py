"""Finding the LoRA files."""

from __future__ import annotations

import os
from pathlib import PurePath

from modules import DUMMY_LORA_NAME

EXTENSIONS = (".safetensors", ".pt")


def scan(folder: str, names: list[str]) -> list[str]:
    """Update ``names`` in place with the LoRAs in ``folder``: relative paths without the extension.

    In place, because the job code and the API share the list. A LoRA that is gone stays out of new
    jobs; a queued job keeps the names it was made with.
    """
    found = []
    for root, _, files in os.walk(folder):
        for file in files:
            if file.endswith(EXTENSIONS):
                found.append(str(PurePath(os.path.relpath(os.path.join(root, file), folder)).with_suffix("")))
    found.sort()
    if len(found) == 1:  # the weights are matched by position, which needs at least two names
        found.append(DUMMY_LORA_NAME)
    names[:] = found
    return names
