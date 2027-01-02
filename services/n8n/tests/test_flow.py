import asyncio

import httpx
import pytest
from conftest import FakeN8n

from n8n_studio import flow
from n8n_studio.catalog import Catalog, UnknownNode, applies
from n8n_studio.flow import Flow, FlowError
from n8n_studio.n8n import N8n

START = {"name": "Start", "type": "n8n-nodes-base.manualTrigger"}
SEND = {"name": "Send", "type": "n8n-nodes-base.telegram", "parameters": {"text": "={{ $('Start').item.json.x }}"}, "credentials": {"telegramApi": "My bot"}}
KEYS = [{"id": "c1", "name": "My bot", "type": "telegramApi"}]


@pytest.fixture()
def catalog():
    made = Catalog(N8n("http://n8n", httpx.MockTransport(FakeN8n())))
    asyncio.run(made.load())
    return made


def edited(catalog, workflow=None, **changes):
    work = Flow(workflow or {"name": "Flow"}, catalog, KEYS)
    work.edit(**changes)
    return work


def test_finding_nodes(catalog):
    assert [r.type for r in catalog.search("telegram")] == ["n8n-nodes-base.telegram"] and catalog.search("bot")[0].tool
    assert catalog.search("nothing like this") == [] and catalog.rows["n8n-nodes-base.set"].versions == [1, 3, 3.4]
    with pytest.raises(UnknownNode, match="Did you mean n8n-nodes-base.telegram"):
        catalog.row("telegram")
    with pytest.raises(UnknownNode, match="no version 9. There are 1, 3, 3.4"):
        catalog.node("n8n-nodes-base.set", 9)


def test_reading_about_a_node(catalog):
    every, sending = catalog.describe("n8n-nodes-base.telegram"), catalog.describe("n8n-nodes-base.telegram", values={"operation": "send"})
    assert "- text (string; required)" in every and "- message (" in every and "- message (" not in sending and "telegramApi (required)" in sending and "<b>" not in sending
    assert "- old" in catalog.describe("n8n-nodes-base.set", 1) and "- old" not in catalog.describe("n8n-nodes-base.set")
    assert "ai_languageModel" in catalog.describe("@n8n/n8n-nodes-langchain.agent") and "from 0 on: true, false" in catalog.describe("n8n-nodes-base.if")


def test_when_a_setting_is_there():
    newer = {"displayOptions": {"show": {"@version": [{"_cnd": {"gte": 2}}], "/mode": ["a"]}}}
    assert applies(newer, 2, {"mode": "a"}) and not applies(newer, 1, {"mode": "a"}) and not applies(newer, 2, {"mode": "b"})
    assert applies(newer, 2, {}) and not applies(newer, 2, {}, sure=True) and applies(newer, 2, {"mode": "={{ $json.mode }}"})
    hidden = {"displayOptions": {"hide": {"mode": ["a"]}}}
    assert not applies(hidden, 1, {"mode": "a"}) and applies(hidden, 1, {"mode": "b"}) and applies(hidden, 1, {}, sure=True)


def test_building(catalog):
    work = edited(catalog, put=[START, SEND], connect=[{"from": "Start", "to": "Send"}])
    got = work.result()
    assert work.problems == [] and work.notes() == [] and got["connections"] == {"Start": {"main": [[{"node": "Send", "type": "main", "index": 0}]]}}
    start, send = got["nodes"]
    assert start["id"] != send["id"] and send["typeVersion"] == 1 and send["credentials"] == {"telegramApi": {"id": "c1", "name": "My bot"}} and send["position"][0] > start["position"][0]


def test_changing_and_renaming(catalog):
    first = edited(catalog, put=[START, SEND], connect=[{"from": "Start", "to": "Send"}]).result()
    work = edited(catalog, first, put=[{"name": "Start", "new_name": "Begin"}, {"name": "Send", "parameters": {"chat": None, "operation": "send"}, "disabled": True}])
    begin, send = work.result()["nodes"]
    assert begin["name"] == "Begin" and send["parameters"] == {"text": "={{ $('Begin').item.json.x }}", "operation": "send"} and send["disabled"]
    assert list(work.result()["connections"]) == ["Begin"] and first["nodes"][0]["name"] == "Start"
    left = edited(catalog, work.result(), delete=["Begin"])
    assert [n["name"] for n in left.result()["nodes"]] == ["Send"] and left.result()["connections"] == {}


def test_what_cannot_be_done_is_left_out(catalog):
    work = edited(catalog, put=[START, {"name": "A"}, {"name": "B", "type": "n8n-nodes-base.nothing"}, {**SEND, "credentials": {"telegramApi": "Other"}}, {**START, "name": "C", "text": "x"}],
                  connect=[{"from": "Start", "to": "Send"}], delete=["Z"])
    assert [n["name"] for n in work.result()["nodes"]] == ["Start"] and len(work.problems) == 6
    assert any("There is My bot" in p for p in work.problems) and any("goes into parameters" in p for p in work.problems)


def test_what_is_missing(catalog):
    work = edited(catalog, put=[{"name": "Send", "type": "n8n-nodes-base.telegram", "parameters": {"operation": "sing", "chat": 1}}, {"name": "Delete", "type": "n8n-nodes-base.telegram", "parameters": {"operation": "delete"}}])
    notes = "\n".join(work.notes())
    assert 'operation can\'t be "sing"' in notes and "no parameter chat" in notes and "There is My bot (c1)" in notes and "Delete: message (Message) is needed" in notes and "Delete: nothing leads to it" in notes


def test_models_and_tools_join_by_themselves(catalog):
    agent = {"name": "Agent", "type": "@n8n/n8n-nodes-langchain.agent"}
    model = {"name": "Model", "type": "@n8n/n8n-nodes-langchain.lmChatOpenAi", "credentials": {}}
    work = edited(catalog, put=[START, agent, model, {**SEND, "name": "Tell", "type": "n8n-nodes-base.telegramTool"}], connect=[{"from": "Start", "to": "Agent"}, {"from": "Model", "to": "Agent"}, {"from": "Tell", "to": "Agent"}])
    joined = work.result()["connections"]
    assert joined["Model"] == {"ai_languageModel": [[{"node": "Agent", "type": "ai_languageModel", "index": 0}]]} and list(joined["Tell"]) == ["ai_tool"]
    places = {n["name"]: n["position"] for n in work.result()["nodes"]}
    assert places["Model"][1] > places["Agent"][1] and places["Tell"][1] == places["Model"][1] and places["Tell"][0] != places["Model"][0]


def test_branches(catalog):
    work = edited(catalog, put=[START, {"name": "If", "type": "n8n-nodes-base.if"}, {"name": "Yes", "type": "n8n-nodes-base.set"}, {"name": "No", "type": "n8n-nodes-base.set"}],
                  connect=[{"from": "Start", "to": "If"}, {"from": "If", "to": "Yes"}, {"from": "If", "to": "No", "output": 1}])
    assert [[e["node"] for e in ends] for ends in work.result()["connections"]["If"]["main"]] == [["Yes"], ["No"]]
    places = [tuple(n["position"]) for n in work.result()["nodes"]]
    assert len(set(places)) == 4
    assert "If -> No (output 1)" in flow.described(work.result())
    fewer = edited(catalog, work.result(), disconnect=[{"from": "If", "to": "No"}])
    assert fewer.problems == [] and len(fewer.result()["connections"]["If"]["main"]) == 1
    assert edited(catalog, work.result(), disconnect=[{"from": "If", "to": "No", "output": 0}]).problems


def test_large_workflows_are_cut():
    nodes = [{"name": f"N{i}", "type": "n8n-nodes-base.code", "parameters": {"jsCode": "x" * 5000}} for i in range(20)]
    text = flow.described({"nodes": nodes, "connections": {}}, 20_000)
    assert len(text) < 25_000 and "more characters" in text and "N19" in text and "x" * 5000 in flow.described({"nodes": nodes, "connections": {}}, only=["N3"])


@pytest.mark.parametrize("workflow", [{}, {"nodes": [{"name": "A"}], "connections": {}}, {"nodes": [START, START], "connections": {}}, {"nodes": [START], "connections": {"Start": {"main": [[{"node": "Gone"}]]}}},
                                      {"nodes": [START], "connections": {"Start": {"main": [["Gone"]]}}}])
def test_bad_workflows(workflow):
    with pytest.raises(FlowError):
        flow.checked(workflow)


def test_what_a_trigger_gets():
    chat, hook = {"type": "@n8n/n8n-nodes-langchain.chatTrigger"}, {"type": "n8n-nodes-base.webhook"}
    assert flow.items_for(chat, "Hi")[0]["chatInput"] == "Hi" and flow.items_for(hook, {"a": 1})[0]["body"] == {"a": 1} and flow.items_for(hook, {"body": 2}) == [{"body": 2}] and flow.items_for(hook, None) is None
    with pytest.raises(FlowError):
        flow.items_for(chat, [1])
