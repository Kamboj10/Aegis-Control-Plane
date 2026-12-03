"""Provider response normalization helpers."""

from __future__ import annotations

import time
import uuid
from typing import Any

from app.services.pricing import estimate_tokens


def new_completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex[:24]}"


def now_ts() -> int:
    return int(time.time())


def _usage(prompt: int, completion: int) -> dict[str, int]:
    return {
        "prompt_tokens": max(0, int(prompt)),
        "completion_tokens": max(0, int(completion)),
        "total_tokens": max(0, int(prompt)) + max(0, int(completion)),
    }


def normalize_ollama_chat(raw: dict[str, Any], model: str, completion_id: str) -> dict[str, Any]:
    message = raw.get("message") if isinstance(raw.get("message"), dict) else {}
    content = message.get("content") or ""
    tool_calls = message.get("tool_calls")
    prompt_tokens = int(raw.get("prompt_eval_count") or 0)
    completion_tokens = int(raw.get("eval_count") or 0)
    if prompt_tokens == 0 and not raw.get("done", True):
        prompt_tokens = estimate_tokens(str(raw))
    finish = "tool_calls" if tool_calls else "length" if raw.get("done_reason") == "length" else "stop"
    response_message: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls:
        response_message["tool_calls"] = tool_calls
    return {
        "id": completion_id,
        "object": "chat.completion",
        "created": now_ts(),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": response_message,
                "finish_reason": finish,
                "logprobs": None,
            }
        ],
        "usage": _usage(prompt_tokens, completion_tokens),
        "system_fingerprint": "aegis-local",
    }


def normalize_cloud_chat(raw: dict[str, Any], model: str, completion_id: str, prompt_estimate: int) -> dict[str, Any]:
    data = dict(raw)
    data.setdefault("id", completion_id)
    data.setdefault("object", "chat.completion")
    data.setdefault("created", now_ts())
    data.setdefault("model", model)
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        message = {"role": "assistant", "content": ""}
        choices = [{"index": 0, "message": message, "finish_reason": "stop"}]
        data["choices"] = choices
    for choice in choices:
        if isinstance(choice, dict):
            message = choice.get("message")
            if not isinstance(message, dict):
                choice["message"] = {"role": "assistant", "content": choice.get("text") or ""}
    usage = data.get("usage")
    if not isinstance(usage, dict) or int(usage.get("total_tokens") or 0) == 0:
        completion_text = ""
        try:
            completion_text = str(choices[0].get("message", {}).get("content") or "")
        except (AttributeError, IndexError):
            completion_text = ""
        data["usage"] = _usage(prompt_estimate, estimate_tokens(completion_text))
    else:
        data["usage"] = _usage(int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0))
    data.setdefault("system_fingerprint", "aegis-cloud")
    return data


def ollama_chunk_to_openai(
    raw: dict[str, Any],
    model: str,
    completion_id: str,
    *,
    first: bool,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    message = raw.get("message") if isinstance(raw.get("message"), dict) else {}
    delta: dict[str, Any] = {}
    if first:
        delta["role"] = "assistant"
    content = message.get("content")
    if content:
        delta["content"] = content
    if message.get("tool_calls"):
        delta["tool_calls"] = message["tool_calls"]
    if finish_reason is not None:
        delta.setdefault("content", "")
    return {
        "id": completion_id,
        "object": "chat.completion.chunk",
        "created": now_ts(),
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": delta,
                "finish_reason": finish_reason,
                "logprobs": None,
            }
        ],
        "system_fingerprint": "aegis-local",
    }


def cloud_chunk_ensure_shape(chunk: dict[str, Any], model: str, completion_id: str) -> dict[str, Any]:
    data = dict(chunk)
    data.setdefault("id", completion_id)
    data.setdefault("object", "chat.completion.chunk")
    data.setdefault("created", now_ts())
    data.setdefault("model", model)
    if "choices" not in data:
        data["choices"] = []
    return data


def usage_from_openai(payload: dict[str, Any]) -> tuple[int, int]:
    usage = payload.get("usage")
    if not isinstance(usage, dict):
        return 0, 0
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
