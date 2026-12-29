from fractions import Fraction

import pytest
from pydantic import ValidationError

from edit_studio.models import Clip, Timeline, Title
from edit_studio.timeline import canvas, place, segments
from edit_studio.titles import draw

VIDEO = {"id": "v", "kind": "video", "width": 1920, "height": 1080, "fps": 29.97, "duration": 60, "audio": True}
CHANGED = {"id": "c", "kind": "video", "width": 848, "height": 480, "fps": 16, "duration": 5, "audio": True, "change": {"source": "v", "start": 3}}
PICTURE = {"id": "p", "kind": "image", "width": 1000, "height": 1500, "duration": 4, "audio": False}
MEDIA = {m["id"]: m for m in (VIDEO, CHANGED, PICTURE)}


def clip(name, end, media="v", **more):
    return Clip(id=name, media=media, end=end, **more)


def test_the_size_of_the_video():
    assert canvas(Timeline(clips=[clip("a", 2)]), MEDIA) == canvas(Timeline(clips=[clip("a", 2, "c")]), MEDIA)  # a changed clip doesn't make it small
    size = canvas(Timeline(clips=[clip("a", 2, "p"), clip("b", 2)]), MEDIA)
    assert (size.width, size.height, size.fps) == (1920, 1080, Fraction(30000, 1001))  # the first video counts, and not the picture before it
    size = canvas(Timeline(clips=[clip("a", 2)], shape="9:16", fps=25), MEDIA, 720)
    assert (size.width, size.height, size.fps) == (720, 1280, 25)
    assert canvas(Timeline(clips=[clip("a", 2, "p")]), MEDIA).fps == 30
    assert canvas(Timeline(), MEDIA).width == 1920


def test_transitions_overlap():
    placed = place([clip("a", 2), clip("b", 4, transition="fade", seconds=1), clip("c", 1, transition="wipe", seconds=5), clip("d", 1, speed=2)], Fraction(30))
    assert [(p.first, p.frames, p.lead) for p in placed] == [(0, 60, 0), (30, 120, 30), (135, 30, 15), (165, 15, 0)]
    pieces = segments(placed)
    assert [(s.first, s.count, len(s.clips)) for s in pieces] == [(0, 30, 1), (30, 30, 2), (60, 75, 1), (135, 15, 2), (150, 15, 1), (165, 15, 1)]
    assert sum(s.count for s in pieces) == placed[-1].first + placed[-1].frames  # without a gap
    before, after = pieces[3].clips
    assert (before.skip, before.count, after.skip) == (105, 15, 0)


def test_pieces_never_have_no_frames():
    placed = place([clip("a", 1), clip("b", 1, transition="fade", seconds=5), clip("c", 1, transition="fade", seconds=5)], Fraction(30))
    assert [(s.count, len(s.clips)) for s in segments(placed)] == [(15, 1), (15, 2), (15, 2), (15, 1)]


@pytest.mark.parametrize("timeline", [
    {"clips": [{"id": "a", "media": "v", "start": 2, "end": 2}]},
    {"clips": [{"id": "a", "media": "v", "end": 2}, {"id": "a", "media": "v", "end": 2}]},
    {"clips": [{"id": "../a", "media": "v", "end": 2}]},
    {"titles": [{"id": "a", "text": "Hi", "colour": "red"}]},
    {"music": []},
])
def test_what_is_no_timeline(timeline):
    with pytest.raises(ValidationError):
        Timeline(**timeline)


def test_titles():
    def box(**more):
        return draw(Title(id="t", text="Hello", **more), 640, 360).getchannel("A").getbbox()

    assert box(position="top")[3] < 120 < 180 < box(position="bottom")[1]
    assert box(size=20)[3] - box(size=20)[1] > 1.5 * (box()[3] - box()[1])
    long = draw(Title(id="t", text="word " * 40 + "x" * 100, size=8), 640, 360).getchannel("A").getbbox()
    assert long[0] > 0 and long[2] < 640
