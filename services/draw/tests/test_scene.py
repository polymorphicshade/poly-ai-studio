import io

import pytest
from PIL import Image

from draw_studio import lettering, picture
from draw_studio.order import put_in_order
from draw_studio.scene import Scene, restored


def drawn(*put, elements=(), delete=(), move=()):
    scene = Scene(list(elements))
    notes, problems = scene.edit(list(put), list(delete), list(move))
    return scene, notes, problems


def shape(name, x, y, **more):
    return {"id": name, "type": "rectangle", "x": x, "y": y, "width": 120, "height": 60, **more}


def test_what_is_written_can_be_read_again():
    given = [shape("a", 0, 0, text="Start", fill="#a5d8ff"), shape("b", 300, 0, rounded=False), {"id": "to-b", "type": "arrow", "from": "a", "to": "b", "text": "then"},
             {"id": "title", "type": "text", "x": 0, "y": -60, "text": "Two boxes", "font_size": 28}]
    scene, _, problems = drawn(*given)
    assert not problems
    said = {e["id"]: e for e in Scene(scene.result()).describe()}
    assert list(said) == ["a", "b", "to-b", "title"] and said["to-b"] == {"id": "to-b", "type": "arrow", "from": "a", "to": "b", "text": "then"}
    assert said["a"] == given[0] and said["b"] == given[1] and said["title"]["font_size"] == 28


def test_an_arrow_is_joined_and_follows():
    scene, *_ = drawn(shape("a", 0, 0), shape("b", 300, 0), {"id": "to-b", "type": "arrow", "from": "a", "to": "b"})
    arrow = scene.at["to-b"]
    assert arrow["startBinding"]["elementId"] == "a" and {"type": "arrow", "id": "to-b"} in scene.at["b"]["boundElements"]
    assert 120 <= arrow["x"] <= 130 and 290 <= arrow["x"] + arrow["points"][-1][0] <= 300
    scene, *_ = drawn(elements=scene.result(), move=[{"ids": ["b"], "dx": 0, "dy": 400}])
    arrow = scene.at["to-b"]
    assert arrow["y"] + arrow["points"][-1][1] > 300
    scene, *_ = drawn(elements=scene.result(), delete=["b"])
    assert scene.at["to-b"]["endBinding"] is None and "to" not in scene.describe(["to-b"])[0]


def test_frames():
    scene, notes, _ = drawn({"id": "home", "type": "frame", "x": 1000, "y": 100, "width": 390, "height": 844, "text": "Home"}, shape("in", 20, 30, frame="home", text="In"), shape("lies-in", 1100, 400))
    assert (scene.at["in"]["x"], scene.at["in"]["y"]) == (1020, 130) and scene.at["lies-in"]["frameId"] == "home" and any("lies-in" in n for n in notes)
    label = scene.label(scene.at["in"])
    x = label["x"]
    scene.edit([{"id": "home", "x": 0}], [], [])
    assert scene.at["in"]["x"] == 20 and label["x"] == x - 1000 and scene.describe(["in"])[0]["x"] == 20
    scene.edit([], ["home"], [])
    assert not scene.at and all(e["isDeleted"] for e in scene.result())


def test_one_bad_element_leaves_the_others():
    scene, _, problems = drawn(shape("a", 0, 0), {"id": "b", "type": "rectangle", "x": 0}, shape("c", 0, 0, fill="red;"), shape("d", 0, 0, colour="red"), {"id": "e", "type": "arrow", "from": "nobody", "to": "a"})
    assert list(scene.at) == ["a"] and [p.split(":")[0] for p in problems] == ["b", "c", "d", "e"]


def test_text_that_does_not_fit_makes_the_shape_higher():
    scene, notes, _ = drawn(shape("a", 0, 0, text="A lot of words that never fit into such a small box, whatever one does"))
    assert scene.at["a"]["height"] > 60 and "didn't fit" in notes[0]
    assert len(lettering.wrap("one two three four", 20, lettering.HAND, 80).split("\n")) > 1


def test_what_is_unknown_stays():
    image = {"id": "photo", "type": "image", "x": 0, "y": 0, "width": 10, "height": 10, "fileId": "f", "customData": {"a": 1}, "version": 3}
    scene, *_ = drawn({"id": "photo", "x": 50}, elements=[image])
    [stored] = scene.result()
    assert stored["fileId"] == "f" and stored["customData"] == {"a": 1} and stored["x"] == 50 and stored["version"] > 3


def test_going_back_is_newer_than_now():
    old = drawn(shape("a", 0, 0))[0].result()
    now = drawn({"id": "a", "x": 99}, shape("b", 0, 200), elements=old)[0].result()
    back = {e["id"]: e for e in restored(old, now)}
    assert back["a"]["x"] == 0 and back["b"]["isDeleted"] and all(back[e["id"]]["version"] > e["version"] for e in now)


def test_order():
    elements = [{"id": str(i), "index": index} for i, index in enumerate(["a1", None, "a0", None, "a2"])]
    put_in_order(elements)
    keys = [e["index"] for e in elements]
    assert keys == sorted(keys) and len(set(keys)) == 5


def test_a_picture():
    scene, *_ = drawn(shape("a", 0, 0, text="Start", fill="#ff0000", sketchy=False), {"id": "b", "type": "ellipse", "x": 300, "y": 0, "width": 90, "height": 60}, {"id": "c", "type": "diamond", "x": 0, "y": 200, "width": 90, "height": 90},
                      {"id": "d", "type": "arrow", "from": "a", "to": "b", "stroke_style": "dashed"}, {"id": "e", "type": "line", "points": [[0, 400], [100, 450]]}, {"id": "f", "type": "text", "x": 0, "y": 500, "text": "Text"})
    whole, part = (Image.open(io.BytesIO(picture.draw(scene.elements, "#ffffff", some))) for some in (None, [scene.at["a"]]))
    assert whole.format == "JPEG" and max(whole.size) <= 2000 and whole.size != part.size
    with pytest.raises(picture.NothingThere):
        picture.draw([], "#ffffff", None)
