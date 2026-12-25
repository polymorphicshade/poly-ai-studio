"""Videos, poses and fitting them onto a character."""

import math

import numpy as np
import pytest
from conftest import walker
from PIL import Image

from wan_animate import pose, video
from wan_animate.mock import BODY, detect
from wan_animate.retarget import BONES, Retarget


def person(dx=0.0, dy=0.0, k=1.0, **more):
    return {"body": [[0.5 + (x - 0.5) * k + dx, 0.5 + (y - 0.5) * k + dy] for x, y in BODY], **more}


# ---------------------------------------------------------------- video


def test_a_video_there_and_back(clip):
    info = video.probe(clip)
    assert (info.width, info.height, info.fps, info.audio) == (160, 288, 30, False) and info.duration == pytest.approx(2, abs=0.05)
    frames = list(video.read_frames(clip))
    assert len(frames) == 60 and np.abs(np.asarray(frames[30], int) - np.asarray(walker(30), int)).mean() < 4
    assert len(list(video.read_frames(clip, fps=15))) == 30
    part = list(video.read_frames(clip, fps=30, size=(64, 64), start=1.0, max_frames=10))
    assert len(part) == 10 and part[0].size == (64, 64)


def test_no_frames(clip, tmp_path):
    with pytest.raises(ValueError, match="no frames"):
        list(video.read_frames(clip, start=30))
    (tmp_path / "x.mp4").write_text("no video")
    with pytest.raises(ValueError, match="no video"):
        video.probe(tmp_path / "x.mp4")


def test_sound_that_is_shorter_than_the_video(loud_clip, tmp_path):
    with video.VideoWriter(tmp_path / "out.mp4", 30, (loud_clip, 1.0)) as writer:
        for i in range(60):
            writer.write(walker(i))
    info = video.probe(tmp_path / "out.mp4")
    assert info.audio and len(list(video.read_frames(tmp_path / "out.mp4"))) == 60


@pytest.mark.parametrize("fmt", video.FORMATS)
def test_export(clip, tmp_path, fmt):
    target = tmp_path / f"x.{fmt}"
    video.export(clip, target, fmt, fps=10, width=80, quality="small")
    assert target.stat().st_size and video.probe(target).width == 80


# ---------------------------------------------------------------- poses over time


def test_following_one_person():
    left, right = person(-0.25, k=0.5), person(0.25, k=0.7)
    poses = [{"people": [right, left]}, {"people": [left, right]}, {"people": []}, {"people": [left, right]}]
    assert pose.follow(poses) == [right, right, None, right]
    assert pose.follow(poses, "left") == [left, left, None, left]
    assert pose.follow(poses, "right") == [right, right, None, right]
    assert pose.follow([{"people": [left]}, {"people": [right, right]}]) == [left, None]  # somebody else


def test_short_gaps_are_filled_and_long_ones_stay():
    track = [person(0.1 * 0), None, None, person(0.03), *[None] * 20, person(0.5)]
    out = pose.steady(track, 0, 30)
    assert out[1]["body"][0][0] == pytest.approx(0.51) and out[2]["body"][0][0] == pytest.approx(0.52)
    assert out[10] is None and out[-1]["body"][0][0] == pytest.approx(1.0)
    assert pose.steady([], 0.5, 30) == []


def test_smoothing_calms_without_lagging():
    rng = np.random.default_rng(0)
    steps = [0.004 * i for i in range(60)]
    shaky = [person(x + float(rng.normal(0, 0.004))) for x in steps]
    out = pose.steady(shaky, 0.6, 30)
    def error(track):
        return np.std([p["body"][0][0] - 0.5 - x for p, x in list(zip(track, steps))[8:-8]])

    assert error(out) < 0.6 * error(shaky)
    assert abs(np.mean([p["body"][0][0] - 0.5 - x for p, x in list(zip(out, steps))[12:-12]])) < 0.002


def test_the_skeleton():
    figure = pose.draw(person(), (480, 832))
    assert figure.size == (480, 832) and figure.getpixel((5, 5)) == (0, 0, 0)
    x, y = BODY[3]
    assert figure.getpixel((int(x * 480), int(y * 832))) == pose.COLORS[3]
    assert pose.draw(None, (64, 64)).getbbox() is None
    assert pose.draw(person(5.0), (64, 64)).getbbox() is None  # outside the frame


def test_the_face():
    figure = detect(walker(10, (480, 832)))["people"][0]
    box = pose.face_box(figure, (480, 832))
    xs = [p[0] * 480 for p in figure["face"]]
    assert box[0] < min(xs) and box[2] > max(xs) and pose.face_crop(walker(0, (480, 832)), box).size == (512, 512)
    assert pose.face_box(person(), (480, 832)) is not None  # from eyes and ears
    assert pose.face_box({"body": [None] * 18}, (480, 832)) is None and pose.face_crop(None, None).getbbox() is None


@pytest.mark.parametrize("shape", pose.MASKS)
def test_the_mask(shape):
    figure = detect(walker(10, (480, 832)))["people"][0]
    mask = np.asarray(pose.person_mask(figure, (480, 832), shape))
    for x, y in figure["body"] + figure["face"]:
        assert mask[int(y * 832), int(x * 480)] == 255
    assert 0.05 < (mask > 0).mean() < 0.6
    assert (np.asarray(pose.person_mask(figure, (480, 832), shape, 0.3)) > 0).sum() > (mask > 0).sum()
    assert not np.asarray(pose.person_mask(None, (480, 832), shape)).any()


# ---------------------------------------------------------------- fitting


def lengths(p, w, h):
    return {(a, b): math.dist([p["body"][a][0] * w, p["body"][a][1] * h], [p["body"][b][0] * w, p["body"][b][1] * h]) for a, b in BONES}


def test_off_keeps_the_frame():
    fit = Retarget("off", [person()], (400, 400), person(), (800, 400))
    out = fit(person())
    assert not fit.matched and out["body"][1] == pytest.approx([0.5, BODY[1][1]]) and out["body"][2][0] == pytest.approx(0.5 - 0.04)


def test_fit_starts_where_the_character_stands():
    motion = [person(0.1 + 0.01 * i, k=0.5) for i in range(5)]
    character = person(-0.1)
    fit = Retarget("fit", motion, (480, 832), character, (480, 832))
    assert fit.matched and fit.scale == pytest.approx(2)
    for a, b in zip(fit(motion[0])["body"], character["body"]):
        assert a == pytest.approx(b, abs=1e-4)
    assert fit(motion[2])["body"][1][0] == pytest.approx(character["body"][1][0] + 0.04, abs=1e-4)
    assert fit(None) is None


def test_bones_take_the_characters_proportions():
    size = (480, 832)
    long_legs = person()
    for i in (9, 12):
        long_legs["body"][i][1] += 0.05
    for i in (10, 13):
        long_legs["body"][i][1] += 0.10
    hand = [[0.63 + 0.001 * i, 0.52] for i in range(21)]
    motion = [person(k=0.6, left_hand=hand)]
    fit = Retarget("bones", motion, size, long_legs, size)
    out = fit(motion[0])
    want, got = lengths(long_legs, *size), lengths(out, *size)
    assert all(got[b] == pytest.approx(want[b], abs=0.1) for b in BONES)
    wrist = math.dist([out["body"][7][0], out["body"][7][1]], out["left_hand"][0])
    assert wrist < 0.1  # the hand stays at the arm


def test_a_portrait_has_no_legs_to_measure():
    bust = person()
    for i in range(8, 14):
        bust["body"][i] = None
    fit = Retarget("bones", [person(k=0.5)], (480, 832), bust, (480, 832))
    assert fit.matched and fit.scale == pytest.approx(2, rel=0.01) and fit(person(k=0.5))["body"][10] is not None


def test_points_that_are_missing():
    half = person()
    half["body"][3] = None
    fit = Retarget("bones", [half], (100, 100), person(), (100, 100))
    out = fit(half)["body"]
    assert out[3] is None and out[4] is not None
    assert not Retarget("bones", [None], (10, 10), person(), (10, 10)).matched
    assert not Retarget("bones", [person()], (10, 10), None, (10, 10)).matched
    with pytest.raises(ValueError):
        Retarget("x", [], (1, 1), None, (1, 1))
