"""Stand-ins for n8n and for the models."""

import copy
import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from model import FakeModel

from n8n_studio.app import create_app
from n8n_studio.config import Settings

OPERATIONS = [{"name": "Send", "value": "send"}, {"name": "Delete", "value": "delete"}]
NODES = [
    {"name": "n8n-nodes-base.manualTrigger", "displayName": "Manual Trigger", "description": "Runs the flow on clicking a button", "group": ["trigger"], "version": 1, "inputs": [], "outputs": ["main"], "properties": []},
    {"name": "n8n-nodes-base.webhook", "displayName": "Webhook", "description": "Starts the workflow when a webhook is called", "group": ["trigger"], "version": [1, 2], "defaultVersion": 2, "inputs": [], "outputs": ["main"],
     "properties": [{"displayName": "Path", "name": "path", "type": "string", "default": "", "required": True}]},
    {"name": "n8n-nodes-base.set", "displayName": "Edit Fields (Set)", "description": "Modify item fields", "group": ["input"], "version": [1], "inputs": ["main"], "outputs": ["main"],
     "properties": [{"displayName": "Old", "name": "old", "type": "string", "default": ""}]},
    {"name": "n8n-nodes-base.set", "displayName": "Edit Fields (Set)", "description": "Modify item fields", "group": ["input"], "version": [3, 3.4], "defaultVersion": 3.4, "inputs": ["main"], "outputs": ["main"],
     "properties": [{"displayName": "Fields", "name": "assignments", "type": "assignmentCollection", "default": {}}]},
    {"name": "n8n-nodes-base.if", "displayName": "If", "description": "Route items to different branches", "group": ["transform"], "version": [2], "inputs": ["main"], "outputs": ["main", "main"], "outputNames": ["true", "false"],
     "properties": [{"displayName": "Conditions", "name": "conditions", "type": "filter", "default": {}}]},
    *({"name": f"n8n-nodes-base.telegram{twin}", "displayName": f"Telegram{' Tool' * bool(twin)}", "description": "Sends messages with <b>Telegram</b>", "codex": {"alias": ["chat", "bot"]}, "group": ["output"], "version": 1,
       "inputs": [] if twin else ["main"], "outputs": ["ai_tool"] if twin else ["main"], "credentials": [{"name": "telegramApi", "required": True}],
       "properties": [{"displayName": "Operation", "name": "operation", "type": "options", "options": OPERATIONS, "default": "send"},
                      {"displayName": "Text", "name": "text", "type": "string", "default": "", "required": True, "displayOptions": {"show": {"operation": ["send"]}}},
                      {"displayName": "Message", "name": "message", "type": "string", "default": "", "required": True, "displayOptions": {"show": {"operation": ["delete"]}}}]} for twin in ("", "Tool")),
    {"name": "@n8n/n8n-nodes-langchain.agent", "displayName": "AI Agent", "description": "Uses tools", "group": ["transform"], "version": 3, "inputs": "={{ [{type: 'ai_languageModel'}, 'main'] }}", "outputs": ["main"], "properties": []},
    {"name": "@n8n/n8n-nodes-langchain.lmChatOpenAi", "displayName": "OpenAI Chat Model", "description": "Run GPT models", "group": ["transform"], "version": 1, "inputs": [], "outputs": ["ai_languageModel"],
     "credentials": [{"name": "openAiApi", "required": True}], "properties": []},
]


def flatted(value):
    """What n8n makes of a run's data: the counterpart of unflatted()."""
    parts = []

    def add(v):
        parts.append(None)
        place = len(parts) - 1
        if isinstance(v, dict):
            parts[place] = {k: str(add(x)) if isinstance(x, (str, dict, list)) else x for k, x in v.items()}
        elif isinstance(v, list):
            parts[place] = [str(add(x)) if isinstance(x, (str, dict, list)) else x for x in v]
        else:
            parts[place] = v
        return place

    add(value)
    return json.dumps(parts)


class FakeN8n:
    """Keeps workflows as n8n does. In a run, each node passes on what the trigger gave, and one of them can fail."""

    def __init__(self):
        self.workflows, self.executions, self.running = {}, {}, True
        self.credentials = [{"id": "c1", "name": "My bot", "type": "telegramApi", "data": "secret"}, {"id": "c2", "name": "AI Studio", "type": "openAiApi"}]
        self.fails, self.slow, self.node_requests, self.stopped = None, 0, 0, []

    def __call__(self, request):
        if not self.running:
            raise httpx.ConnectError("refused")
        assert "Mozilla" in request.headers["user-agent"]  # n8n answers nobody else
        method, path, body = request.method, request.url.path, json.loads(request.content) if request.content else {}
        if path == "/healthz/readiness":
            return httpx.Response(200, json={"status": "ok"})
        if path == "/types/nodes.json":
            self.node_requests += 1
            if request.headers.get("if-none-match") == "one":
                return httpx.Response(304)
            return httpx.Response(200, text="[\n" + ",\n".join(map(json.dumps, NODES)) + "\n]\n", headers={"etag": "one"})
        if path == "/rest/credentials":
            return httpx.Response(200, json={"data": self.credentials})
        if path == "/rest/workflows" and method == "GET":
            rows = [{k: v for k, v in w.items() if k not in ("nodes", "connections")} for w in self.workflows.values() if not w["isArchived"]]
            start = int(request.url.params["skip"])
            return httpx.Response(200, json={"count": len(rows), "data": rows[start:start + int(request.url.params["take"])]})
        if path == "/rest/workflows":
            workflow_id = f"wf{len(self.workflows) + 1}"
            self.workflows[workflow_id] = {**body, "id": workflow_id, "versionId": "v1", "activeVersionId": None, "active": False, "isArchived": False, "updatedAt": "2027-01-01", "checksum": "sum1"}
            return self.data(self.workflows[workflow_id])
        if path == "/rest/executions":
            return self.data({"results": [{k: v for k, v in e.items() if k != "data"} for e in reversed(self.executions.values())], "count": len(self.executions)})
        if found := re.fullmatch(r"/rest/executions/([\w-]+)(/stop)?", path):
            if (run := self.executions.get(found[1])) is None:
                return httpx.Response(404, json={"code": 404, "message": "Execution not found"})
            if found[2]:
                self.stopped.append(found[1])
                return self.data({})
            run["polls"] += 1
            return self.data(run if run["polls"] > self.slow else {**run, "status": "running", "data": flatted({})})
        found = re.fullmatch(r"/rest/workflows/([\w-]+)(?:/(\w+))?", path)
        workflow = self.workflows.get(found[1]) if found else None
        if workflow is None:
            return httpx.Response(404, json={"code": 404, "message": "No such workflow"})
        match method, found[2]:
            case "PATCH", None:
                assert body.pop("expectedChecksum") == workflow["checksum"]
                number = int(workflow["versionId"][1:]) + 1
                workflow |= body | {"versionId": f"v{number}", "checksum": f"sum{number}"}
            case "POST", "activate":
                workflow |= {"activeVersionId": body["versionId"], "active": True}
            case "POST", "deactivate":
                workflow |= {"activeVersionId": None, "active": False}
            case "POST", "archive":
                workflow |= {"isArchived": True, "activeVersionId": None, "active": False}
            case "POST", "run":
                return self.data(self.run(workflow, body["triggerToStartFrom"]))
        return self.data(workflow)

    @staticmethod
    def data(value):
        return httpx.Response(200, json={"data": copy.deepcopy(value)})

    def run(self, workflow, start):
        trigger = next(n for n in workflow["nodes"] if n["name"] == start["name"])
        if not start.get("data") and trigger["type"].endswith("webhook"):
            return {"waitingForWebhook": True}
        items = start["data"]["data"]["main"][0] if start.get("data") else [{"json": {}}]
        ran, error = {}, None
        for node in workflow["nodes"]:
            if node["name"] == self.fails:
                error = {"message": "It broke", "node": {"name": node["name"]}}
                ran[node["name"]] = [{"executionStatus": "error", "executionTime": 1, "error": error}]
                break
            ran[node["name"]] = [{"executionStatus": "success", "executionTime": 1, "data": {"main": [items]}}]
        execution = str(len(self.executions) + 1)
        self.executions[execution] = {"id": execution, "workflowId": workflow["id"], "workflowName": workflow["name"], "status": "error" if error else "success", "mode": "manual", "startedAt": "2027-01-01", "stoppedAt": "2027-01-01",
                                      "polls": 0, "data": flatted({"resultData": {"runData": ran, **({"error": error} if error else {})}})}
        return {"executionId": execution}


class World:
    def __init__(self, client, n8n, model):
        self.client, self.n8n, self.model = client, n8n, model

    def create(self, name="Flow", **more):
        r = self.client.post("/api/workflows", json={"name": name, **more})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def ask(self, workflow, prompt, *answers):
        """Returns the chat after the work."""
        self.model.answers += answers
        r = self.client.post(f"/api/workflows/{workflow}/ask", data={"prompt": prompt})
        assert r.status_code == 202, r.text
        for _ in range(1000):
            got = self.client.get(f"/api/workflows/{workflow}/chat").json()
            if got["run"]["state"] == "idle":
                return got
            time.sleep(0.01)
        raise AssertionError("It is still at work")

    def results(self):
        """What the model was told by its tools."""
        return [b for r in self.model.requests[1:] for b in r.body["messages"][-1]["content"] if b.get("type") == "tool_result"]

    def mcp(self, method, call=1, **params):
        return self.client.post("/api/mcp", json={"jsonrpc": "2.0", "id": call, "method": method, "params": params}).json()

    def tool(self, name, **given):
        return self.mcp("tools/call", name=name, arguments=given)["result"]


@pytest.fixture()
def world(tmp_path):
    n8n, model = FakeN8n(), FakeModel()
    app = create_app(Settings(data_dir=tmp_path / "chats"), model.client(), httpx.MockTransport(n8n))
    with TestClient(app) as client:
        yield World(client, n8n, model)
