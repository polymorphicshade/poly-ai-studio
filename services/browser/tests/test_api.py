import json

import pytest

from browser_studio.tools import definitions


def test_open_and_close(studio):
    assert studio.client.get("/api/state").json() == {"problem": None, "https_port": 0, "running": False, "starting": False}
    assert studio.client.get("/api/tabs").json() == [] and not studio.control.running  # asking opens nothing
    assert studio.client.post("/api/open").status_code == 204 and studio.control.running
    assert studio.client.post("/api/open", json={"url": "add-ons"}).status_code == 204
    assert studio.client.get("/api/tabs").json() == [{"tab": 1, "title": "Shop", "url": "https://shop.example/"}, {"tab": 2, "title": "", "url": "https://chromewebstore.google.com/category/extensions"}]
    assert studio.client.post("/api/open", json={"url": "file:///etc/passwd"}).status_code == 422
    assert studio.client.post("/api/close").status_code == 204 and not studio.control.running
    studio.control.problem = "No sandbox"
    assert studio.client.get("/api/state").json()["problem"] == studio.client.get("/api/health").json()["problem"] == "No sandbox"
    assert studio.client.post("/api/open").status_code == 502


def test_the_model_uses_the_page_that_is_open(studio):
    entry = studio.ask("Which bags are there?", [("click", {"ref": "3"})], "A green and a blue one.")
    first = studio.model.requests[0].body
    assert "Tab 1: Shop (https://shop.example/) <- this is open" in str(first["messages"]) and {t["name"] for t in first["tools"]} == {t["name"] for t in definitions()}
    told = studio.results()[0]
    assert "https://shop.example/bags" in told and "A green bag" in told and "from_line" in told and len(told) < 9000
    assert entry["text"] == "A green and a blue one." and [s["ok"] for s in entry["steps"]] == [True] and entry["error"] is None


def test_what_is_new_after_something(studio):
    studio.ask("Look for hats", [("read_page", {}), ("write", {"ref": "1", "text": "hats"}), ("click", {"ref": "[2]"})], "None.")
    page, wrote, clicked = studio.results()
    assert '[2] button "Go"' in page and "hats" in wrote
    assert clicked.startswith("Done. New or different in the page:\nNothing was found") and "# Shop" not in clicked


def test_passwords_are_for_people(studio):
    entry = studio.ask("Sign in", [("write", {"ref": "4", "text": "secret"})], "Please sign in yourself.")
    assert "Only the user" in studio.results()[0] and entry["steps"][0]["ok"] is False
    assert not any(method == "Input.insertText" for method, _ in studio.devtools.sent)


def test_what_is_out_of_reach(studio):
    studio.use("open_page", url="https://shop.example/")
    for url in ("file:///etc/passwd", "chrome://settings", "javascript:alert(1)", "not a page"):
        assert studio.client.post("/api/tools/open_page", json={"given": {"url": url}}).status_code == 422
    studio.devtools.add("chrome-extension://vault/popup.html")
    assert "extension" not in studio.use("list_tabs")
    refused = studio.client.post("/api/tools/open_page", json={"given": {"url": "http://192.168.1.9/"}})
    assert refused.status_code == 422 and "BROWSER_LOCAL_ADDRESSES" in refused.json()["detail"]
    # AI Studio itself shows what is kept from models, even if somebody lets the browser reach it
    assert "AI Studio itself" in studio.use("open_page", url="http://192.168.1.2:8080/")
    for tool in ("read_page", "look"):
        response = studio.client.post(f"/api/tools/{tool}", json={"given": {}})
        assert response.status_code == 422 and "Private" not in response.text


def test_a_question_of_the_page(studio):
    studio.use("read_page")
    studio.devtools.listeners["S-T1"]("Page.javascriptDialogOpening", {"type": "confirm", "message": "Really?"})
    refused = studio.client.post("/api/tools/click", json={"given": {"ref": "2"}})
    assert refused.status_code == 422 and "Really?" in refused.json()["detail"]
    studio.use("answer", yes=True)
    assert "Bags" in studio.use("click", ref="3")


def test_long_pages(studio):
    first = studio.use("open_page", url="https://shop.example/bags")
    start = int(first.rpartition("from_line ")[2].partition(",")[0])
    assert f"Line {start - 4}\n" in studio.use("read_page", from_line=start) and "Line 2999" not in first
    found = studio.use("read_page", find="blue")
    assert "A blue bag" in found and "Line 9\n" not in found
    assert "None of its" in studio.use("read_page", find="zebra")


def test_files(studio):
    assert "Downloaded: manual.pdf" in studio.use("download")
    assert [f["name"] for f in studio.client.get("/api/files").json()] == ["manual.pdf"]
    answer = studio.client.get("/api/files/manual.pdf")
    assert answer.content == b"%PDF-" and answer.headers["content-type"] == "application/octet-stream" and "attachment" in answer.headers["content-disposition"]
    assert studio.client.post("/api/files", files={"file": ("../manual.pdf", b"x")}).json() == {"name": "manual (2).pdf"}
    studio.use("give_files", ref="5", names=["manual (2).pdf"])
    assert "/data/downloads/manual (2).pdf" in str(studio.devtools.sent)
    assert studio.client.post("/api/tools/give_files", json={"given": {"ref": "5", "names": ["../chat/chat.json"]}}).status_code == 422
    for name in ("..%2Fchat%2Fchat.json", "nothing", "%2E%2E"):
        assert studio.client.get(f"/api/files/{name}").status_code == 404
    assert studio.client.delete("/api/files/manual.pdf").status_code == 204 and len(list(studio.files.iterdir())) == 1


def test_attached_files_can_be_given_to_a_page(studio):
    studio.ask("Upload this", "Done.", files=[("files", ("notes.txt", b"Hello"))])
    assert (studio.files / "notes.txt").read_bytes() == b"Hello" and "give_files: notes.txt" in str(studio.model.requests[0].body["messages"])


def test_pictures(studio):
    entry = studio.ask("How does it look?", [("look", {})], "Nice.")
    assert studio.results()[0][0]["type"] == "image" and studio.client.get(f"/api/chat/images/{entry['steps'][0]['image']}").status_code == 200
    studio.client.patch("/api/chat", json={"sees": False})
    studio.ask("And now?", "No idea.")
    assert not {"look", "click_at"} & {t["name"] for t in studio.model.requests[-1].body["tools"]}


def test_without_a_browser(studio):
    studio.control.problem = "The browser doesn't start"
    entry = studio.ask("Hello")
    assert entry["error"] == "The browser doesn't start" and not studio.model.requests


def test_mcp(studio):
    def call(method, **params):
        return studio.client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).json()["result"]

    assert call("initialize", protocolVersion="2025-06-18")["protocolVersion"] == "2025-06-18"
    assert {t["name"] for t in call("tools/list")["tools"]} == {t["name"] for t in definitions()}
    answer = call("tools/call", name="open_page", arguments={"url": "shop.example/bags"})
    assert answer["isError"] is False and "A green bag" in answer["content"][0]["text"]
    assert call("tools/call", name="look", arguments={})["content"][0]["type"] == "image"
    assert call("tools/call", name="click", arguments={"ref": "99"})["isError"] is True
    assert studio.client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202


@pytest.mark.parametrize("given", [{}, {"url": ""}, {"url": "https://"}])
def test_wrong_addresses(studio, given):
    assert studio.client.post("/api/tools/open_page", json={"given": given}).status_code == 422


def test_the_tools_are_short():
    assert len(json.dumps(definitions())) < 7000  # they come with every request
