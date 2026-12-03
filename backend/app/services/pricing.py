"""FinOps pricing helpers."""

from __future__ import annotations

import json
import math
from functools import lru_cache

from app.config import get_settings


@lru_cache(maxsize=1)
def pricing_table() -> dict[str, dict[str, float]]:
    cfg = get_settings()
    try:
        raw = json.loads(cfg.cloud_pricing_json)
    except json.JSONDecodeError:
        raw = {}
    table: dict[str, dict[str, float]] = {}
    for model, prices in raw.items():
        if isinstance(prices, dict):
            table[model.lower()] = {
                "input": float(prices.get("input", 1.0)),
                "output": float(prices.get("output", 3.0)),
            }
    table.setdefault("default", {"input": 1.0, "output": 3.0})
    return table


def normalize_model_name(model: str | None) -> str:
    if not model:
        return ""
    name = model.strip().lower()
    for prefix in ("cloud/", "openai/", "local/", "ollama/"):
        if name.startswith(prefix):
            name = name[len(prefix) :]
    return name


def price_for(model: str | None) -> dict[str, float]:
    table = pricing_table()
    name = normalize_model_name(model)
    if name in table:
        return table[name]
    # Longest prefix match handles dated snapshots e.g. gpt-4o-2024-08-06.
    candidates = [key for key in table if key != "default" and name.startswith(key)]
    if candidates:
        return table[max(candidates, key=len)]
    return table["default"]


def estimate_cost(provider: str, model: str | None, prompt_tokens: int, completion_tokens: int) -> float:
    """Estimate cost in USD.  Local inference is always zero marginal cost."""
    if provider == "local":
        return 0.0
    prices = price_for(model)
    cost = (prompt_tokens / 1_000_000) * prices["input"] + (completion_tokens / 1_000_000) * prices["output"]
    return round(cost, 8)


def estimate_tokens(text: str) -> int:
    """Conservative token estimate (~4 chars/token) used for pre-flight quotas."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def estimate_prompt_tokens(messages: list[dict[str, object]] | list[str]) -> int:
    total = 0
    for item in messages:
        if isinstance(item, str):
            total += estimate_tokens(item)
        else:
            content = item.get("content")
            if isinstance(content, str):
                total += estimate_tokens(content)
            elif isinstance(content, list):
                total += sum(estimate_tokens(str(part.get("text", ""))) for part in content if isinstance(part, dict))
            total += 4  # message framing overhead
    return max(total, 1)
