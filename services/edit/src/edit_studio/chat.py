"""Qwen Chat, reached through AI Studio's gateway, which gives each request its turn on the GPU."""

from __future__ import annotations

import base64
import json
import re

import httpx

from .prompts import for_chat


class ChatError(Exception):
    """The chat model couldn't do its part. The message is for people."""


class Chat:
    def __init__(self, gateway_url: str, transport: httpx.AsyncBaseTransport | None = None):
        # A request can wait long for its turn on the GPU, so only connecting has a limit.
        self.client = httpx.AsyncClient(base_url=gateway_url, transport=transport, timeout=httpx.Timeout(None, connect=5.0), trust_env=False)

    async def close(self) -> None:
        await self.client.aclose()

    async def running(self) -> bool:
        try:
            rows = (await self.client.get("/api/status", timeout=10)).json().get("services", [])
            return any(r.get("id") == "qwen-chat" and r.get("state") != "offline" for r in rows)
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    async def improve(self, prompt: str, frames: list[bytes], pictures: list[bytes]) -> str:
        """The instruction in more detail, by a model that has seen the video."""
        seen = [{"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{base64.b64encode(p).decode()}"}} for p in (*frames, *pictures)]
        request = {
            "messages": [{"role": "system", "content": for_chat(len(frames), len(pictures))}, {"role": "user", "content": [*seen, {"type": "text", "text": f"The user wants: {prompt}"}]}],
            "reasoning_effort": "off", "temperature": 0.6, "max_tokens": 1000, "stream": True,
        }
        text = []
        try:
            # Streamed, so that hanging up makes the model stop at once.
            async with self.client.stream("POST", "/v1/chat/completions", json=request) as response:
                if response.status_code != 200:
                    raise ChatError(f"Qwen Chat: {self._reason(await response.aread()) or response.status_code}")
                async for line in response.aiter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    chunk = json.loads(line[5:])
                    if "error" in chunk:
                        raise ChatError(f"Qwen Chat: {self._reason(line[5:].encode())}")
                    text += [c["delta"].get("content") or "" for c in chunk.get("choices", []) if c.get("delta")]
        except httpx.ConnectError as e:
            raise ChatError("AI Studio's gateway can't be reached") from e
        except httpx.HTTPError as e:
            raise ChatError(f"Qwen Chat stopped answering: {e or type(e).__name__}") from e
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            raise ChatError("Qwen Chat gave an answer that can't be read") from e
        answer = " ".join(re.sub(r"<think>.*?</think>", "", "".join(text), flags=re.S).split()).strip("\"“”' ")
        if not answer:
            raise ChatError("Qwen Chat had no answer. Try again")
        return answer[:4000]

    @staticmethod
    def _reason(body: bytes) -> str:
        try:
            found = json.loads(body)
            found = found.get("detail") or found.get("error") or ""
            return str(found.get("message") if isinstance(found, dict) else found)
        except (ValueError, AttributeError):
            return ""
