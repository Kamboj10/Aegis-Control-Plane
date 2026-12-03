"""SSE streaming translation for both providers."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.gateway.providers import (
    cloud_chunk_ensure_shape,
    ollama_chunk_to_openai,
    usage_from_openai,
)
from app.services.pricing import estimate_tokens


@dataclass
class StreamAccumulator:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    content_parts: list[str] = field(default_factory=list)
    finish_reason: str | None = None
    error: str | None = None

    def add_content(self, text: str | None) -> None:
        if text:
            self.content_parts.append(text)

    @property
    def content(self) -> str:
        return "".join(self.content_parts)


def sse(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


SSE_DONE = "data: [DONE]\n\n"


async def stream_provider(
    provider: str,
    source: AsyncIterator[dict[str, Any]],
    *,
    model: str,
    completion_id: str,
    prompt_estimate: int,
    acc: StreamAccumulator,
) -> AsyncIterator[str]:
    """Translate provider chunks into OpenAI-compatible SSE frames."""
    acc.prompt_tokens = max(acc.prompt_tokens, prompt_estimate)
    saw_finish = False
    if provider == "local":
        first = True
        async for raw in source:
            message = raw.get("message") if isinstance(raw.get("message"), dict) else {}
            content = message.get("content")
            acc.add_content(content)
            tool_calls = message.get("tool_calls")
            if raw.get("done"):
                acc.prompt_tokens = int(raw.get("prompt_eval_count") or acc.prompt_tokens)
                acc.completion_tokens = int(raw.get("eval_count") or 0)
                finish = "tool_calls" if tool_calls else "length" if raw.get("done_reason") == "length" else "stop"
                chunk = ollama_chunk_to_openai(raw, model, completion_id, first=first, finish_reason=finish)
                acc.finish_reason = finish
                yield sse(chunk)
                saw_finish = True
                break
            chunk = ollama_chunk_to_openai(raw, model, completion_id, first=first)
            first = False
            yield sse(chunk)
        if not saw_finish:
            acc.finish_reason = "stop"
            yield sse(ollama_chunk_to_openai({}, model, completion_id, first=False, finish_reason="stop"))
    else:
        async for raw in source:
            chunk = cloud_chunk_ensure_shape(raw, model, completion_id)
            if isinstance(chunk.get("error"), dict):
                acc.error = "cloud stream error"
                # Do not forward raw upstream error bodies to the client.
                yield sse({"error": {"message": "cloud stream error", "type": "upstream_error", "code": "upstream_error"}})
                break
            prompt, completion = usage_from_openai(chunk)
            if completion:
                acc.completion_tokens = completion
            if prompt:
                acc.prompt_tokens = prompt
            choices = chunk.get("choices") or []
            if choices and isinstance(choices[0], dict):
                delta = choices[0].get("delta") or {}
                if isinstance(delta, dict):
                    acc.add_content(delta.get("content"))
                reason = choices[0].get("finish_reason")
                if reason:
                    acc.finish_reason = str(reason)
                    saw_finish = True
            yield sse(chunk)

    if acc.prompt_tokens == 0:
        acc.prompt_tokens = prompt_estimate
    if acc.completion_tokens == 0:
        acc.completion_tokens = estimate_tokens(acc.content)

    if acc.finish_reason is None:
        acc.finish_reason = "stop"

    # A terminal usage frame helps OpenAI-compatible clients that surface it;
    # it is safe to ignore for those that do not.
    if not acc.error:
        yield sse(
            {
                "id": completion_id,
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "model": model,
                "choices": [],
                "usage": {
                    "prompt_tokens": acc.prompt_tokens,
                    "completion_tokens": acc.completion_tokens,
                    "total_tokens": acc.prompt_tokens + acc.completion_tokens,
                },
                "system_fingerprint": f"aegis-{provider}",
            }
        )
    yield SSE_DONE
