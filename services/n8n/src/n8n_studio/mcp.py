"""The tools for other programs, over the Model Context Protocol: one address that takes JSON-RPC and answers with JSON. Nothing is
remembered between requests, so there are no sessions and no streams."""

from __future__ import annotations

import logging
from typing import Any

from studio_common.agent import ToolError

from . import __version__
from .n8n import N8nError
from .tools import Tools, definitions
from .work import NODE

log = logging.getLogger("uvicorn.error")
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # of the protocol, the newest first. What is used here is the same in all of them
READS = {"find_nodes", "read_node", "read_workflow", "read_run", "list_runs", "list_credentials", "list_workflows"}
ABOUT = f"""These tools build and run workflows in n8n. Find nodes with find_nodes and read_node each one before you use it. Build with edit_workflow, which says what is still wrong or missing, and try it with run_workflow. Switch a workflow on with publish_workflow when it should work by itself.
The node {NODE} uses the models of AI Studio, which run on the same machine: text, pictures, speech, transcripts, sounds, music, videos and the notebook. It needs no credential.
Keys and passwords belong into n8n's credentials, which only a person can add."""


def _tools() -> list[dict[str, Any]]:
    return [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"],
             "annotations": {"readOnlyHint": t["name"] in READS, "destructiveHint": t["name"] in ("edit_workflow", "run_workflow"), "openWorldHint": t["name"] == "run_workflow"}} for t in definitions(False)]


def _error(call: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": call, "error": {"code": code, "message": message}}


def _said(text: str, failed: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": text}], "isError": failed}


async def answer(message: Any, tools: Tools) -> dict[str, Any] | None:
    """The answer to one message. None for those that want none."""
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return _error(None, -32600, "This isn't a JSON-RPC 2.0 message")
    if "method" not in message or "id" not in message:  # an answer, or a notification
        return None
    call, method, params = message["id"], message["method"], message.get("params") or {}
    if not isinstance(params, dict):
        return _error(call, -32602, "params has to be an object")
    match method:
        case "initialize":
            wanted = params.get("protocolVersion")
            result: dict[str, Any] = {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0], "capabilities": {"tools": {}},
                                      "serverInfo": {"name": "ai-studio-n8n", "title": "n8n in AI Studio", "version": __version__}, "instructions": ABOUT}
        case "ping":
            result = {}
        case "tools/list":
            result = {"tools": _tools()}
        case "tools/call":
            name, given = params.get("name"), params.get("arguments") or {}
            if not isinstance(given, dict) or name not in {t["name"] for t in definitions(False)}:
                return _error(call, -32602, f"There is no tool called {name}" if isinstance(given, dict) else "arguments has to be an object")
            try:
                result = _said(await tools.use(name, given, lambda **_: None))
            except (ToolError, N8nError) as e:
                result = _said(str(e), True)
            except Exception as e:
                log.exception("A tool failed")
                result = _said(f"Something went wrong: {e}", True)
        case _:
            return _error(call, -32601, f"There is no method {method}")
    return {"jsonrpc": "2.0", "id": call, "result": result}
