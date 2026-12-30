"""The conversation with a model that uses tools until what it was asked for is done.

All providers are asked through Anthropic's Messages API, by way of AI Studio's gateway: Qwen Chat and OpenRouter have it too.

Each request is a conversation of its own that begins with things as they are and what was said before. So it doesn't matter which
model did the last one, or what somebody has changed by hand since. While it goes on, it is only added to."""

from __future__ import annotations

import base64
import re
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal
from urllib.parse import unquote

import anthropic
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

DEFAULT_MODEL = "claude-opus-5-6"
Provider = Literal["local", "anthropic", "openrouter"]


class Settings(BaseModel):
    """Who does the work."""
    model_config = ConfigDict(extra="forbid")

    provider: Provider = Field("local", description="local: Qwen Chat. anthropic and openrouter: with the key in AI Studio's settings")
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = Field("", description="The provider's name of the model. Needed for openrouter; empty: the usual one. For local: "
                                                                                                           "anything that `CHAT_MODEL` can be, or a `model` from `GET /api/qwen-chat/models`")
    effort: Literal["low", "medium", "high", "xhigh", "max"] = Field("medium", description="How much the model thinks. Not passed on to openrouter")
    sees: bool = Field(True, description="Whether the model can see pictures")
    steps: int = Field(40, ge=1, le=200, description="After how many answers of the model a request ends, finished or not")

    @model_validator(mode="after")
    def _model(self):
        if self.provider == "openrouter" and not self.model:
            raise ValueError("Choose one of OpenRouter's models")
        return self

    @property
    def who(self) -> str:
        """A short name for the model."""
        if self.provider == "local":  # it can be the address of a file
            return unquote(self.model).rstrip("/").rpartition("/")[2].removesuffix(".gguf") or "Qwen Chat"
        return self.model or "Anthropic"

    def changed(self, new: dict[str, Any]) -> Settings:
        """With some of them different. Raises ValueError with a message for people."""
        before = self.model_dump()
        if new.get("provider", self.provider) != self.provider:
            before["model"] = ""  # one provider's name means something else to another one, such as a download
        try:
            return Settings(**before | new)
        except ValidationError as e:
            raise ValueError("; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}".removeprefix(": ") for x in e.errors())) from e


class AgentError(Exception):
    """The work ended early. The message is for people."""


class ToolError(Exception):
    """A tool couldn't do it. The model is told why, and goes on."""


Report = Callable[..., None]
Use = Callable[[str, dict[str, Any], Report], Awaitable[str | list[dict[str, Any]]]]


def text(said: str) -> dict[str, Any]:
    return {"type": "text", "text": said}


def image(jpeg: bytes) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}


def tool(name: str, description: str, properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    """``required``: all of them if it is left out."""
    properties = properties or {}
    return {"name": name, "description": description, "input_schema": {"type": "object", "properties": properties, "required": list(properties) if required is None else required}}


class Agent:
    def __init__(self, gateway_url: str, http_client: Any = None):
        """``http_client``: for tests, instead of the network."""
        paths = {"local": "", "anthropic": "/providers/anthropic", "openrouter": "/providers/openrouter"}
        # The gateway adds the keys. What is given here only keeps the library from looking for one.
        self.clients = {name: anthropic.AsyncAnthropic(base_url=gateway_url + path, api_key="ai-studio", timeout=900, max_retries=2, http_client=http_client)
                        for name, path in paths.items()}

    async def close(self) -> None:
        for client in self.clients.values():
            await client.close()

    @staticmethod
    def _request(settings: Settings, system: str, tools: list[dict[str, Any]]) -> dict[str, Any]:
        """What is the same in every round."""
        model = "qwen" if settings.provider == "local" else settings.model or DEFAULT_MODEL  # Qwen Chat takes any name there
        out: dict[str, Any] = {"model": model, "max_tokens": 16_000, "system": system, "tools": tools}
        if settings.provider == "local":
            out["output_config"] = {"effort": settings.effort}
            if settings.model:
                out["extra_body"] = {"use_model": settings.model}
        elif settings.provider == "anthropic":
            out["cache_control"] = {"type": "ephemeral"}
            if re.match(r"claude-(opus|sonnet|fable|mythos|haiku)-5", model):  # older ones differ in what they take
                out |= {"max_tokens": 64_000, "output_config": {"effort": settings.effort}}
                if "haiku" not in model:  # if its safety checks decline a harmless request, another model answers it
                    out |= {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
        return out

    async def work(self, settings: Settings, system: str, tools: list[dict[str, Any]], content: list[dict[str, Any]], use: Use, report: Report) -> str:
        """Returns the model's last words. ``use`` does what a tool is for. ``report(step=…)`` for each thing that was done,
        ``report(text=…)`` while the model writes."""
        client, request = self.clients[settings.provider], self._request(settings, system, tools)
        messages: list[dict[str, Any]] = [{"role": "user", "content": content}]
        for number in range(1, settings.steps + 1):
            report(text="", number=number)
            answer = await self._ask(client, request, messages, report)
            said = "\n\n".join(b.text.strip() for b in answer.content if b.type == "text" and b.text.strip())
            calls = [b for b in answer.content if b.type == "tool_use"]
            if answer.stop_reason == "refusal":
                raise AgentError("The model declined this request")
            if answer.stop_reason == "pause_turn" or answer.stop_reason == "tool_use" and calls:
                messages.append({"role": "assistant", "content": [_plain(b) for b in answer.content]})
                if said:
                    report(step={"kind": "say", "text": said})
                if calls:  # all results in one message
                    messages.append({"role": "user", "content": [await self._use(call, use, report) for call in calls]})
                continue
            if answer.stop_reason == "max_tokens":
                raise AgentError("The model's answer was too long and was cut off. Ask for less at once" + (f"\n\n{said}" if said else ""))
            if answer.stop_reason not in ("end_turn", "stop_sequence"):
                raise AgentError(f"The model stopped early ({answer.stop_reason})")
            return said
        raise AgentError(f"It isn't finished after {settings.steps} steps. Write \"go on\" to continue, or allow more steps")

    @staticmethod
    async def _ask(client: anthropic.AsyncAnthropic, request: dict[str, Any], messages: list[dict[str, Any]], report: Report) -> Any:
        source = client.beta.messages if "betas" in request else client.messages
        try:
            async with source.stream(**request, messages=messages) as stream:
                async for event in stream:
                    if event.type == "text":
                        report(text=event.snapshot)
                answer = await stream.get_final_message()
        except anthropic.APIStatusError as e:
            raise AgentError(_reason(e)) from e
        except anthropic.APIConnectionError as e:
            raise AgentError("The model can't be reached, or stopped in the middle of its answer") from e
        except (anthropic.AnthropicError, ValueError) as e:  # such as arguments for a tool that aren't JSON
            raise AgentError(f"The model gave an answer that can't be read: {e}") from e
        report(usage=answer.usage)
        return answer

    @staticmethod
    async def _use(call: Any, use: Use, report: Report) -> dict[str, Any]:
        result: dict[str, Any] = {"type": "tool_result", "tool_use_id": call.id}
        try:
            return result | {"content": await use(call.name, call.input if isinstance(call.input, dict) else {}, report)}
        except ToolError as e:
            return result | {"is_error": True, "content": str(e)}


def _plain(block: Any) -> dict[str, Any]:
    """A part of the answer as it came, to send it back."""
    return {k: v for k, v in block.to_dict(mode="json").items() if k != "parsed_output"}


def _reason(e: anthropic.APIStatusError) -> str:
    body = e.body if isinstance(e.body, dict) else {}
    error = body.get("error", body)
    said = str(error.get("message") if isinstance(error, dict) else error or "") or e.message
    if "too long" in said or "context" in said and e.status_code == 400:
        return f"The model can't hold any more of this work. What is done is kept: write \"go on\" to continue. ({said})"
    if "image" in said and e.status_code in (400, 404, 500):
        return f"This model may not be able to see pictures. If so, turn that off in its settings. ({said})"
    if e.status_code == 503 and not said:
        return "The model isn't running"
    return f"The model's server says: {said}"
