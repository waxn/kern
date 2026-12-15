"""A streamed OpenAI-compatible chat completion (``"stream": true``), read as it arrives.

``post(...)`` sends the request, calls ``on_text`` with each piece of the answer's text (and
``on_reasoning`` with each piece of a model's separate reasoning, when it sends one) and returns the
whole completion in the shape of a non-streamed one: ``{"choices": [{"message": {...}, "finish_reason"}],
"usage": {...}, "model", "id"}``. Tool calls arrive in pieces (their id and name first, the arguments in
fragments) and are joined by their ``index``. Network and HTTP errors are raised as urllib raises them.
"""

from __future__ import annotations

import json
import urllib.request


class StreamError(Exception):
    """The server sent an error in the middle of the stream."""


def post(url: str, headers: dict, payload: dict, timeout: float, on_text=None, on_reasoning=None) -> dict:
    body = {**payload, "stream": True}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={**headers, "Content-Type": "application/json", "Accept": "text/event-stream"})
    text, reasoning, calls = [], [], {}
    out: dict = {"usage": None, "model": None}
    finish = None
    with urllib.request.urlopen(req, timeout=timeout) as res:
        if "application/json" in (res.headers.get("Content-Type") or ""):
            return json.loads(res.read().decode("utf-8", "replace"))  # a server that ignored "stream"
        for raw in res:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                err = chunk["error"]
                raise StreamError(err.get("message") if isinstance(err, dict) else str(err))
            if isinstance(chunk.get("usage"), dict):
                out["usage"] = chunk["usage"]
            out["model"] = chunk.get("model") or out["model"]
            out["id"] = chunk.get("id") or out.get("id")
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                finish = choice.get("finish_reason") or finish
                piece = delta.get("content")
                if isinstance(piece, str) and piece:
                    text.append(piece)
                    if on_text:
                        on_text(piece)
                for key in ("reasoning", "reasoning_content"):
                    r = delta.get(key)
                    if isinstance(r, str) and r:
                        reasoning.append(r)
                        if on_reasoning:
                            on_reasoning(r)
                for tc in delta.get("tool_calls") or []:
                    i = tc.get("index", len(calls))
                    slot = calls.setdefault(i, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
                    if tc.get("id"):
                        slot["id"] = tc["id"]
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]
    message: dict = {"role": "assistant", "content": "".join(text)}
    if reasoning:
        message["reasoning"] = "".join(reasoning)
    if calls:
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return {"choices": [{"message": message, "finish_reason": finish}], "usage": out["usage"] or {}, "model": out["model"],
            "id": out.get("id")}
