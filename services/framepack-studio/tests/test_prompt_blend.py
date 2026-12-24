"""Timestamped prompts: which prompt each section of a video gets (modules/prompt_handler.py). No torch or models needed."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from modules.prompt_handler import PromptBlend, parse_timestamped_prompt  # noqa: E402


def generate(text, seconds, blend, kind="F1", window=9):
    """The mix for every section, in the order the worker makes them."""
    parts = PromptBlend(parse_timestamped_prompt(text, seconds, window, kind), blend)
    sections = max(round(seconds * 30 / (window * 4)), 1)
    return [parts.at(max((i * window * 4 - 3) / 30, 0.01)) for i in range(sections)]


def test_a_prompt_blends_into_the_next_where_it_changes():
    made = generate("[0s: A] [6s: B]", 12, 4)
    mixes = [mix for _, mix in made]
    change = [prompt for prompt, _ in made].index("B")
    assert 4 <= change <= 6  # around the middle, not at the second section
    assert mixes[:change] == [{"A": 1.0}] * change
    assert mixes[change:change + 4] == [{"A": 0.75, "B": 0.25}, {"A": 0.5, "B": 0.5}, {"A": 0.25, "B": 0.75}, {"B": 1.0}]
    assert all(mix == {"B": 1.0} for mix in mixes[change + 4:])


def test_models_that_generate_from_the_end_start_with_the_last_prompt():
    mixes = [mix for _, mix in generate("[0s: A] [6s: B]", 12, 2, kind="Original")]
    assert mixes[0] == {"B": 1.0} and mixes[-1] == {"A": 1.0} and mixes.count({"A": 0.5, "B": 0.5}) == 1


def test_changes_closer_together_than_the_blend_go_on_from_the_mix():
    mixes = [mix for _, mix in generate("[0s: A] [2.2s: B] [4.4s: C]", 12, 4)]
    assert all(sum(mix.values()) == pytest.approx(1) for mix in mixes)
    assert any(len(mix) == 3 for mix in mixes) and mixes[-1] == {"C": 1.0}
    for one, two in zip(mixes, mixes[1:]):  # no jumps
        assert all(abs(one.get(p, 0) - two.get(p, 0)) <= 0.25 + 1e-9 for p in "ABC")


@pytest.mark.parametrize("blend", [0, 1, None, "x"])
def test_without_blending_the_prompt_changes_at_once(blend):
    assert {tuple(mix.items()) for _, mix in generate("[0s: A] [6s: B]", 12, blend)} == {(("A", 1.0),), (("B", 1.0),)}


def test_one_prompt():
    assert generate("Just this", 5, 4) == [("Just this", {"Just this": 1.0})] * 4
