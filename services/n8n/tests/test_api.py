import json

START = {"name": "Start", "type": "n8n-nodes-base.manualTrigger"}
HOOK = {"name": "Hook", "type": "n8n-nodes-base.webhook", "parameters": {"path": "order"}}
SEND = {"name": "Send", "type": "n8n-nodes-base.telegram", "parameters": {"text": "Hello"}, "credentials": {"telegramApi": "My bot"}}
JOINED = [{"from": "Start", "to": "Send"}]


def edit(**given):
    return [("edit_workflow", {"title": "Build it", **given})]


def test_the_model_builds_and_tries_it(world):
    workflow = world.create()
    got = world.ask(workflow, "Send me a message", [("find_nodes", {"query": "telegram"})], [("read_node", {"type": "n8n-nodes-base.telegram"})], edit(put=[START, SEND], connect=JOINED), [("run_workflow", {})], "It sends a message.")
    asked, answer = got["chat"]
    assert answer["text"] == "It sends a message." and [s["text"] for s in answer["steps"]] == ["Build it", "Run the workflow"] and all(s["ok"] for s in answer["steps"]) and answer["workflows"] == [{"id": workflow, "name": "Flow"}]
    assert len(world.n8n.workflows[workflow]["nodes"]) == 2
    found, read, edited, ran = [r["content"] for r in world.results()]
    assert found.startswith("n8n-nodes-base.telegram (") and "Parameters:" in read and edited == "Done." and json.loads(ran)["status"] == "success"
    first = world.model.requests[0].body
    assert "There are no nodes." in first["messages"][0]["content"][0]["text"] and "workflow" not in first["tools"][2]["input_schema"]["required"]


def test_taking_it_back(world):
    workflow = world.create(nodes=[HOOK])
    world.client.post(f"/api/workflows/{workflow}/publish", json={"on": True})
    got = world.ask(workflow, "More", edit(put=[SEND], name="New"), [("publish_workflow", {"on": False})], [("create_workflow", {"name": "Other"})], "Done.")
    assert len(world.n8n.workflows[workflow]["nodes"]) == 2 and not world.n8n.workflows[workflow]["activeVersionId"]
    undo = got["chat"][-1]["undo"]
    got = world.client.post(f"/api/workflows/{workflow}/undo/{undo}").json()
    now = world.n8n.workflows[workflow]
    assert [n["name"] for n in now["nodes"]] == ["Hook"] and now["name"] == "Flow" and now["activeVersionId"] == "v1" and world.n8n.workflows["wf2"]["isArchived"]
    assert got["chat"][-1]["note"] and got["chat"][-2]["undone"] and world.client.post(f"/api/workflows/{workflow}/undo/{undo}").status_code == 404


def test_what_goes_wrong_is_told_to_the_model(world):
    workflow = world.create(nodes=[HOOK])
    world.n8n.fails = "Hook"
    got = world.ask(workflow, "Try", edit(), edit(delete=["Nobody"]), [("run_workflow", {})], [("run_workflow", {"input": {"id": 1}})], [("read_workflow", {"workflow": "none"})], [("dance", {})], "Sorry.")
    empty, nobody, waits, failed, none, dance = world.results()
    assert all(r["is_error"] for r in (empty, nobody, waits, none, dance)) and "Nothing was changed" in nobody["content"] and "give an input" in waits["content"]
    assert json.loads(failed["content"])["error"] == "Hook: It broke" and not got["chat"][-1]["steps"][-1]["ok"]


def test_n8n_is_gone(world):
    workflow = world.create()
    world.n8n.running = False
    r = world.client.get("/api/workflows")
    assert r.status_code == 503 and "not running" in r.json()["detail"] and world.client.post(f"/api/workflows/{workflow}/ask", data={"prompt": "x"}).status_code == 503
    assert "not running" in world.client.get("/api/health").json()["problem"] and "not running" in world.tool("list_workflows")["content"][0]["text"]


def test_a_program_builds_a_workflow(world):
    workflow = world.create(nodes=[{**START, "typeVersion": 1, "position": [0, 0]}])
    path = f"/api/workflows/{workflow}"
    got = world.client.post(f"{path}/edit", json={"put": [{**SEND, "parameters": {}}, {"name": "X"}], "connect": JOINED}).json()
    assert [n["name"] for n in got["nodes"]] == ["Start", "Send"] and "needs a type" in got["problems"][0] and got["notes"] == ["Send: text (Text) is needed"]
    assert world.client.post(f"{path}/edit", json={"delete": ["X"]}).status_code == 422
    got = world.client.patch(path, json={"name": "Other", "nodes": [START], "connections": {}}).json()
    assert got["name"] == "Other" and len(got["nodes"]) == 1 and world.client.patch(path, json={"nodes": [{"name": "A"}]}).status_code == 422
    assert world.client.post(f"{path}/publish", json={"on": True}).json()["published"] and world.client.get("/api/workflows").json()[0]["on"]
    assert not world.client.post(f"{path}/edit", json={"name": "Third"}).json()["published"]
    assert world.client.delete(path).status_code == 204 and world.client.get("/api/workflows").json() == []


def test_running(world):
    workflow = world.create(nodes=[HOOK, START])
    path = f"/api/workflows/{workflow}/run"
    got = world.client.post(path, json={"trigger": "Hook", "input": {"id": 7}}).json()
    assert got["status"] == "success" and got["nodes"][0]["output"] == [[{"headers": {}, "params": {}, "query": {}, "body": {"id": 7}}]] and got["nodes"][0]["items"] == [1]
    assert world.client.post(path, json={"trigger": "Hook"}).status_code == 422 and world.client.post(path, json={"trigger": "Nothing"}).status_code == 422
    world.n8n.slow = 10**6
    assert world.client.post(path, json={"wait": 0}).json()["status"] == "running"  # with the manual one
    world.n8n.slow = 0
    assert [r["id"] for r in world.client.get("/api/runs", params={"workflow": workflow}).json()] == ["2", "1"]
    assert [n["name"] for n in world.client.get("/api/runs/1?node=Start").json()["nodes"]] == ["Start"] and world.client.get("/api/runs/99").status_code == 404
    assert world.client.post("/api/runs/2/stop").status_code == 204 and world.n8n.stopped == ["2"]
    assert world.client.post(f"/api/workflows/{world.create()}/run", json={}).status_code == 422


def test_what_there_is(world):
    assert [n["type"] for n in world.client.get("/api/nodes", params={"q": "telegram"}).json()] == ["n8n-nodes-base.telegram"] and len(world.client.get("/api/nodes").json()) == 7
    got = world.client.get("/api/nodes/@n8n/n8n-nodes-langchain.agent").json()
    assert got["description"]["displayName"] == "AI Agent" and "AI Agent" in got["text"] and world.client.get("/api/nodes/none").status_code == 404
    assert world.client.get("/api/nodes/n8n-nodes-base.telegram", params={"parameters": "[1]"}).status_code == 422
    assert "secret" not in world.client.get("/api/credentials").text and "My bot" in world.client.get("/api/credentials").text


def test_mcp(world):
    got = world.mcp("initialize", protocolVersion="2025-06-18")["result"]
    assert got["protocolVersion"] == "2025-06-18" and got["capabilities"] == {"tools": {}} and world.mcp("initialize", protocolVersion="1")["result"]["protocolVersion"] == "2025-11-25"
    tools = {t["name"]: t for t in world.mcp("tools/list")["result"]["tools"]}
    assert "workflow" in tools["edit_workflow"]["inputSchema"]["required"] and tools["read_node"]["annotations"]["readOnlyHint"]
    made = world.tool("create_workflow", name="From outside")["content"][0]["text"].rpartition(" ")[2]
    assert world.tool("edit_workflow", workflow=made, title="Build", put=[START, SEND], connect=JOINED) == {"content": [{"type": "text", "text": "Done."}], "isError": False}
    assert json.loads(world.tool("run_workflow", workflow=made)["content"][0]["text"])["status"] == "success"
    assert world.tool("edit_workflow", title="x")["isError"] and world.mcp("tools/call", name="dance")["error"]["code"] == -32602 and world.mcp("dance")["error"]["code"] == -32601
    assert world.client.post("/api/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    assert len(world.client.post("/api/mcp", json=[{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in (1, 2)]).json()) == 2
    assert world.client.post("/api/mcp", content="{").status_code == 400 and world.client.get("/api/mcp").status_code == 405


def test_settings_and_the_chat(world):
    workflow = world.create()
    path = f"/api/workflows/{workflow}"
    assert world.client.patch(path, json={"chat": {"provider": "openrouter"}}).status_code == 422
    world.client.patch(path, json={"chat": {"provider": "anthropic", "effort": "high"}})
    assert world.client.get(f"{path}/chat").json()["settings"]["effort"] == "high" and world.client.post(f"{path}/ask", data={"prompt": " "}).status_code == 422
    assert world.client.delete(f"{path}/chat").json()["chat"] == [] and world.client.get("/api/workflows/none/chat").status_code == 404
