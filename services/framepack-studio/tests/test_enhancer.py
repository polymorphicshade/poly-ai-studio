"""The prompt enhancer asks its model what the enhancer_prompt_template setting says. Fake model; no torch needed."""

import importlib
import json
import sys
import types

import pytest

from test_api import env  # noqa: F401  (sets up the environment for modules.*)

from modules import paths
from modules.settings import ENHANCER_PROMPT_TEMPLATE, UNUSED_ENHANCER_PROMPT_TEMPLATE, Settings


@pytest.fixture()
def enhancer(monkeypatch):
    """modules.llm_enhancer with a model that answers "better", and what it was asked in `asked`."""
    torch = types.ModuleType("torch")
    torch.cuda = types.SimpleNamespace(is_available=lambda: False, empty_cache=lambda: None)
    transformers = types.ModuleType("transformers")
    transformers.AutoModelForCausalLM = transformers.AutoTokenizer = None
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "transformers", transformers)
    monkeypatch.delitem(sys.modules, "modules.llm_enhancer", raising=False)
    module = importlib.import_module("modules.llm_enhancer")
    module.asked = []

    class Inputs:
        input_ids = [[1]]

        def to(self, device):
            return self

    class Tokenizer:
        def apply_chat_template(self, messages, **_):
            module.asked.append(messages[-1]["content"])
            return ""

        def __call__(self, *_, **__):
            return Inputs()

        def batch_decode(self, *_, **__):
            return ['"better"']

    module.tokenizer = Tokenizer()
    module.model = types.SimpleNamespace(generate=lambda *_, **__: [[1, 2]])
    yield module
    sys.modules.pop("modules.llm_enhancer", None)


def test_the_template_is_what_the_model_is_asked(enhancer):
    assert enhancer.enhance_prompt("a {red} fox", 'As JSON {"a": 1}: {text_to_enhance}!') == "better"
    assert enhancer.enhance_prompt("a fox", "Make it scary.") == "better"
    assert enhancer.enhance_prompt("a fox", "") == "better"
    assert enhancer.asked == ['As JSON {"a": 1}: a {red} fox!', "Make it scary.\n\na fox", "a fox"]


def test_every_timed_part_uses_the_template(enhancer):
    assert enhancer.enhance_prompt("[1s: waves] [3s: jumps]", "Scary: {text_to_enhance}") == "[1s: better] [3s: better]"
    assert enhancer.asked == ["Scary: waves", "Scary: jumps"]


def test_the_unused_default_in_a_settings_file_is_replaced():
    file = paths.SETTINGS_DIR / "settings.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    before = file.read_bytes() if file.exists() else None
    try:
        for saved, expected in ((UNUSED_ENHANCER_PROMPT_TEMPLATE, ENHANCER_PROMPT_TEMPLATE), ("Mine: {text_to_enhance}", "Mine: {text_to_enhance}")):
            file.write_text(json.dumps({"enhancer_prompt_template": saved, "mp4_crf": 20}))
            settings = Settings()
            assert settings.get("enhancer_prompt_template") == expected and settings.get("mp4_crf") == 20
    finally:
        file.unlink() if before is None else file.write_bytes(before)
