import math
from pathlib import Path

import pytest
from conftest import HAND, STANDING

from animation_studio import plan
from animation_studio.models import SECTION, Settings

AVATAR, MOTION = {"width": 300, "height": 400}, {"width": 320, "height": 180}


def moved(person, k, dx=0.0, dy=0.0):
    return [[x * k + dx, y * k + dy] for x, y in person]


def test_both_services_fit_motions_the_same_way():
    here = Path(__file__).parents[1]
    assert (here / "src/animation_studio/retarget.py").read_bytes() == (here.parent / "wan/wan_animate/retarget.py").read_bytes()


def test_the_size_of_the_pictures():
    assert plan.canvas(Settings(), AVATAR, None) == (896, 1184)
    assert plan.canvas(Settings(aspect="video"), AVATAR, MOTION) == (1376, 768)
    assert plan.canvas(Settings(aspect="video"), AVATAR, None) == (896, 1184)
    assert plan.canvas(Settings(aspect="1:1", picture_size=768), AVATAR, MOTION) == (768, 768)
    w, h = plan.canvas(Settings(), {"width": 5000, "height": 100}, None)
    assert w <= 4096 and 256 <= h  # what Qwen Image takes


def test_a_raised_arm_stays_in_the_picture():
    size = (900, 1200)
    up = [list(p) for p in STANDING]
    up[4] = [0.3, -0.2]
    [first, second], matched = plan.fit_poses([{"body": STANDING}, {"body": up}], {"width": 900, "height": 1200}, {"body": STANDING}, size, Settings())
    assert matched
    assert all(0.02 <= v <= 0.98 for p in (first, second) for q in p["body"] for v in q)
    # Both are made smaller by the same amount, so the character doesn't change its size.
    legs = [math.dist(p["body"][8], p["body"][9]) for p in (first, second)]
    assert legs[0] == pytest.approx(legs[1], abs=1e-3) and legs[0] < 0.18
    [_, out], _ = plan.fit_poses([{"body": STANDING}, {"body": up}], {"width": 900, "height": 1200}, {"body": STANDING}, size, Settings(keep_inside=False))
    assert out["body"][4][1] == pytest.approx(-0.2, abs=1e-3)


def test_hands_and_face_can_be_left_out():
    person = {"body": STANDING, "left_hand": HAND, "right_hand": None, "face": [[0.5, 0.1]] * 68}
    fit = lambda **s: plan.fit_poses([person], MOTION, {"body": STANDING}, (900, 1200), Settings(**s))[0][0]
    assert fit().keys() == {"body", "left_hand"}
    assert fit(hands=False, face=True).keys() == {"body", "face"}


def test_without_a_body_in_the_avatar_the_poses_stay_as_they_are():
    [person], matched = plan.fit_poses([{"body": STANDING}], {"width": 100, "height": 100}, None, (1000, 1000), Settings())
    assert not matched and person["body"] == STANDING


def test_the_person_the_video_is_about():
    small, big = {"body": moved(STANDING, 0.2)}, {"body": STANDING}
    assert plan.largest({"people": [small, big, {"body": [None] * 18}]}) is big
    assert plan.largest({"people": []}) is None and plan.largest(None) is None


@pytest.mark.parametrize("times, settings, lengths, speed", [
    ([0, 1.2, 3.6], {}, [1.2, 2.4], 1.0),
    # Poses that come fast after each other are made slowly, then sped up.
    ([0, 0.4, 0.8, 1.6], {}, [1.2, 1.2, 2.4], 3.0),
    ([0, 1.2, 2.4], {"speed": 2}, [1.2, 1.2], 2.0),
    ([0, 1, 2], {"timing": "even", "part_seconds": 2.5}, [2.5, 2.5], 1.0),
    # A loop has one more part, back to the start.
    ([0, 0.6, 1.2], {"loop": True}, [1.2, 1.2, 1.2], 2.0),
])
def test_timing(times, settings, lengths, speed):
    assert plan.timing(times, Settings(**settings), 1.8 if settings.get("loop") else 10) == (lengths, speed)


def test_timing_stays_in_what_framepack_can_do():
    for times in ([0, 0.04, 0.08], [0, 0.04, 60], [0, 500]):
        for speed in (0.25, 1, 4):
            lengths, faster = plan.timing(times, Settings(speed=speed), 600)
            assert all(1 <= s <= 120 and s / SECTION == pytest.approx(round(s / SECTION)) for s in lengths) and 0.25 <= faster <= 4


def test_the_prompt_names_the_pictures():
    one, two = plan.picture_prompt(Settings(description="A knight."), False), plan.picture_prompt(Settings(background="plain", background_text="green"), True)
    assert "<image1>" in one and "<image2>" not in one and "A knight. " in one
    assert "<image2>" in two and "plain, even colour: green" in two


def test_the_box_around_the_head():
    size = (1000, 1000)
    box = plan.head({"body": STANDING}, size)
    assert box == [380, 10, 620, 240]
    assert plan.head({"body": [None, *STANDING[1:]]}, size) is None  # from behind
    assert plan.head({"body": [*STANDING[:14], None, None, *STANDING[16:]]}, size) is None
    without_neck = plan.head({"body": [STANDING[0], None, *STANDING[2:]]}, size)
    assert without_neck[0] < 440 and without_neck[2] > 560
    assert plan.head({"body": STANDING}, (40, 40)) is None  # too small to paint
