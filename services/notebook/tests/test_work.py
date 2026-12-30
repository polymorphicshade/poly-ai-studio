import pytest

from notebook.work import changed, difference
from studio_common.agent import ToolError


def test_writing_a_page(world):
    world.write("Shopping", "milk, eggs")
    _, answer = world.ask("Make this a list", [("edit_page", {"name": "Shopping", "changes": [{"old": "milk, eggs", "new": "- milk\n- eggs"}]}), ("write_page", {"name": "Recipes", "text": "See [[Shopping]]"})],
                          "It is a list now.", page="Shopping")
    assert world.text("Shopping") == "- milk\n- eggs" and world.text("Recipes") == "See [[Shopping]]\n"
    assert answer["pages"] == ["Shopping", "Recipes"] and [s["text"] for s in answer["steps"]] == ["Edit Shopping", "Write Recipes"]
    first, second, *_ = world.history()
    assert first["id"] == answer["version"] and first["title"] == "Make this a list" and first["model"] == "Qwen Chat" and second["title"] == "Add Shopping"
    said = [b["text"] for b in world.model.requests[0].body["messages"][0]["content"]]
    assert "- Shopping" in said[0] and '<open_page name="Shopping">\nmilk, eggs\n</open_page>' in said

    world.client.post(f"/api/history/{answer['version']}/undo")
    assert world.text("Shopping") == "milk, eggs" and "Recipes" not in world.names()
    chat = world.client.get("/api/chat").json()["chat"]
    assert chat[-2]["undone"] and chat[-1]["note"]


def test_it_has_to_read_what_it_changes(world):
    world.write("Plan", "one")

    async def meanwhile():
        (world.folder / "Plan.md").write_text("somebody else's", "utf-8")
        return [("edit_page", {"name": "Plan", "changes": [{"old": "one", "new": "two"}]})]

    world.ask("Change the plan", [("write_page", {"name": "Plan", "text": "x"})], [("read_page", {"name": "Plan"})], meanwhile, [("edit_page", {"name": "None", "changes": []})], "Sorry.")
    results = [r.body["messages"][-1]["content"][0] for r in world.model.requests[1:]]
    assert "haven't seen" in results[0]["content"] and results[1]["content"] == "one" and "was changed since" in results[2]["content"] and "no page" in results[3]["content"]
    assert world.text("Plan") == "somebody else's"


def test_other_tools(world):
    world.write("Ideas", "a")
    world.write("Plan", "[[Ideas]]")
    *_, answer = world.ask("Tidy up", [("search", {"words": "ideas"}), ("list_pages", {})], [("rename_page", {"name": "Ideas", "new_name": "Thoughts"})],
                           [("edit_page", {"name": "Plan", "changes": [{"old": "", "new": "More"}]}), ("delete_page", {"name": "Welcome"})], [("read_page", {"name": "Welcome"})], [("delete_page", {"name": "Welcome"})],
                           "Done.", page="Plan")
    results = [b for r in world.model.requests[1:] for b in r.body["messages"][-1]["content"]]
    assert "Ideas" in results[0]["content"] and "- Plan" in results[1]["content"] and "Plan" in results[2]["content"] and results[4]["is_error"]
    assert world.names() == ["Plan", "Thoughts"] and world.text("Plan") == "[[Thoughts]]\n\nMore\n" and answer["renamed"] == {"Ideas": "Thoughts"} and set(answer["pages"]) == {"Plan", "Thoughts", "Welcome"}


def test_people_write_at_the_same_time(world):
    world.write("Mine", "one")

    async def meanwhile():
        (world.folder / "Mine.md").write_text("two", "utf-8")
        return "Done."

    world.ask("Write", [("write_page", {"name": "New", "text": "x"})], meanwhile)
    first, second, *_ = world.history()
    assert [p["name"] for p in first["pages"]] == ["New"] and [p["name"] for p in second["pages"]] == ["Mine"] and second["model"] is None


def test_a_question_makes_no_version(world):
    before = len(world.history())
    _, answer = world.ask("What is this?", "A notebook.", files=[("a.txt", b"hello")], selection="Welcome", page="Welcome")
    assert answer["text"] == "A notebook." and "version" not in answer and len(world.history()) == before
    said = [b["text"] for b in world.model.requests[0].body["messages"][0]["content"]]
    assert "<selection>\nWelcome\n</selection>" in said and "hello" in said


def test_settings(world):
    assert world.client.patch("/api/chat", json={"settings": {"provider": "anthropic"}}).json()["settings"]["provider"] == "anthropic"
    assert world.client.patch("/api/chat", json={"settings": {"effort": "some"}}).status_code == 422
    assert world.client.post("/api/run", data={"prompt": " "}).status_code == 422 and world.client.delete("/api/chat").json()["chat"] == []


def test_changed():
    assert changed("a b a", [{"old": "b", "new": "c"}, {"old": "a", "new": "x", "everywhere": True}]) == "x c x"
    assert changed("", [{"old": "", "new": "new"}]) == "new" and changed("a\n", '[{"old": "", "new": "b"}]') == "a\n\nb\n"
    for wrong in ([], "x", [{"old": "a"}], [{"old": "a", "new": ""}], [{"old": "z", "new": ""}]):
        with pytest.raises(ToolError):
            changed("a b a", wrong)
    assert difference("a\nb", "a\nc\nd") == "2 lines written, 1 line taken away"
