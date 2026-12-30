"""A stand-in for the models: it gives the answers that a test has put there, as the real ones stream them."""

import json
from types import SimpleNamespace

import httpx2 as httpx  # what the anthropic library uses


class FakeModel:
    """An answer is a text, a list of texts and tool calls (name, input), or a tuple of why it stopped and one of those."""

    def __init__(self):
        self.answers, self.requests = [], []

    async def __call__(self, request):
        self.requests.append(SimpleNamespace(path=request.url.path, headers=request.headers, body=json.loads(await request.aread())))
        answer = self.answers.pop(0)
        if isinstance(answer, httpx.Response):
            return answer
        if callable(answer):
            answer = await answer()
        stop, blocks = "end_turn", []
        if isinstance(answer, tuple):
            stop, answer = answer
        for part in [answer] if isinstance(answer, str) else answer:
            if isinstance(part, str):
                blocks.append({"type": "text", "text": part})
            else:
                stop = "tool_use" if stop == "end_turn" else stop
                blocks.append({"type": "tool_use", "id": f"toolu_{len(self.requests)}_{len(blocks)}", "name": part[0], "input": part[1]})
        events = [{"type": "message_start", "message": {"id": "msg", "type": "message", "role": "assistant", "model": "m", "content": [], "stop_reason": None, "stop_sequence": None,
                                                        "usage": {"input_tokens": 100, "output_tokens": 1}}}]
        for i, b in enumerate(blocks):
            empty = {"text": {"text": ""}, "tool_use": {"input": {}}}[b["type"]]
            events.append({"type": "content_block_start", "index": i, "content_block": b | empty})
            delta = {"type": "text_delta", "text": b["text"]} if b["type"] == "text" else {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}
            events += [{"type": "content_block_delta", "index": i, "delta": delta}, {"type": "content_block_stop", "index": i}]
        events += [{"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 20}}, {"type": "message_stop"}]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    def client(self):
        return httpx.AsyncClient(transport=httpx.MockTransport(self))
