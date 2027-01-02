"""REA, which gives agents the tools for reverse engineering, with Ghidra behind them: https://github.com/morluto/rea

It is in the image for the Reverse Engineer service. Claude Code knows it from services/reverse/agent/managed-mcp.json, and OpenCode from the rest of
its configuration. Both pass their environment on to it."""

from __future__ import annotations

from typing import Any

from .models import Setup

TARGETS, ANALYSIS = "/targets", "/analysis"  # where agents find the files to look into, and what Ghidra has found out about them
# Groups of REA's tools. An agent that reads the descriptions of all its tools with every request only gets the ones for programs: these take
# about 25,000 tokens, and all there are about 100,000. Claude Code looks a tool up when it needs it, so it can have more.
TOOLS = ("session", "direct", "enhanced", "managed")
MORE_TOOLS = (*TOOLS, "native", "artifact", "application", "electron", "javascript-runtime", "android", "pcap")
RUNS_PROGRAMS = ("capture_process_scenario",)  # those in TOOLS that do. For MORE_TOOLS: services/reverse/agent/managed-settings.json


def looks_up_tools(setup: Setup) -> bool:
    """That takes a model and a provider that know about it: Anthropic's do, and Qwen Chat. With OpenRouter it depends."""
    return setup.cli == "claude" and setup.provider != "openrouter"


def environment(setup: Setup, memory: str, minutes: int) -> dict[str, str]:
    searches = looks_up_tools(setup)
    return {"REA_MCP_TOOL_FAMILIES": ",".join(MORE_TOOLS if searches else TOOLS), **({"ENABLE_TOOL_SEARCH": "true"} if searches else {}),
            "REA_GHIDRA_CHECKPOINT_DIR": f"{ANALYSIS}/ghidra",  # REA makes this one itself: nobody else may be able to read it
            "REA_GHIDRA_STARTUP_TIMEOUT_MS": str(minutes * 60_000), "GHIDRA_HEADLESS_MAXMEM": memory,
            "MCP_TIMEOUT": "60000", "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": str(_patience(minutes))}  # Claude Code's, to wait for REA


def _patience(minutes: int) -> int:
    """Longer than REA's own, so that it can say itself what took too long."""
    return (minutes + 5) * 60_000


def for_opencode(minutes: int) -> dict[str, Any]:
    """Parts of its configuration."""
    return {"mcp": {"rea": {"type": "local", "command": ["rea", "mcp"], "enabled": True, "timeout": _patience(minutes)}},
            "permission": {f"rea_{name}": "deny" for name in RUNS_PROGRAMS}}
