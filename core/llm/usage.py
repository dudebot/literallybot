from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional
import time

_PRICING_USD_PER_MTOK: Dict[str, Dict[str, tuple]] = {
    "openai": {
        "gpt-5.5": (5.00, 30.00),
        "gpt-5.4": (2.50, 15.00),
        "gpt-5.4-mini": (0.75, 4.50),
        "gpt-5.4-nano": (0.20, 1.25),
    },
    "anthropic": {
        "claude-sonnet-5": (3.00, 15.00),
        "claude-haiku-4-5": (1.00, 5.00),
        "claude-opus-4-8": (5.00, 25.00),
    },
    "xai": {
        "grok-4.7": (2.00, 6.00),
        "grok-4.6": (2.00, 6.00),
        "grok-4.5": (2.00, 6.00),
        "grok-4.3": (1.25, 2.50),
        "grok-4.20-0309-reasoning": (1.25, 2.50),
        "grok-4.20-0309-non-reasoning": (1.25, 2.50),
        "grok-4-fast": (0.20, 0.50),
    },
}


def _is_openrouter_free(provider: str, model: str) -> bool:
    return provider == "openrouter" and model.endswith(":free")


def _match_prices(provider: str, model: str) -> Optional[tuple]:
    if _is_openrouter_free(provider, model):
        return (0.0, 0.0)
    provider_prices = _PRICING_USD_PER_MTOK.get(provider)
    if not provider_prices:
        return None
    prices = provider_prices.get(model)
    if prices is None:
        matches = [(known, p) for known, p in provider_prices.items()
                   if model.startswith(known)]
        if matches:
            prices = max(matches, key=lambda kv: len(kv[0]))[1]
    return prices


def known_output_price(provider: str, model: str) -> Optional[float]:
    if provider == "ollama":
        return 0.0
    prices = _match_prices(provider, model)
    return prices[1] if prices else None


@dataclass
class UsageRecord:
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: Optional[float] = None
    timestamp: float = field(default_factory=time.time)
    tool_calls: int = 0
    cached_prompt_tokens: int = 0
    reasoning_tokens: int = 0
    requests: int = 1


def _config_prices(model_info) -> Optional[tuple]:
    try:
        prompt = float(model_info["cost_per_mtok_input"])
        completion = float(model_info["cost_per_mtok_output"])
        ratio = float(model_info.get("cache_input_ratio", 0.10))
    except (KeyError, TypeError, ValueError):
        return None
    return prompt, prompt * ratio, completion


def estimate_cost(record: UsageRecord, model_info=None) -> Optional[float]:
    configured = _config_prices(model_info or {})
    if configured is not None:
        prompt_price, cached_price, completion_price = configured
    else:
        prices = _match_prices(record.provider, record.model)
        if prices is None:
            return None
        prompt_price, completion_price = prices
        cached_price = prompt_price
        if record.provider == "xai":
            for prefix, price in (("grok-4.7", 0.50), ("grok-4.6", 0.50),
                                  ("grok-4.5", 0.30), ("grok-4.3", 0.20), ("grok-4.20", 0.20)):
                if record.model.startswith(prefix):
                    cached_price = price
                    if record.prompt_tokens >= 200_000:
                        prompt_price *= 2
                        cached_price *= 2
                        completion_price *= 2
                    break
    cached = max(0, min(record.prompt_tokens, record.cached_prompt_tokens))
    cost = ((record.prompt_tokens - cached) * prompt_price
            + cached * cached_price
            + record.completion_tokens * completion_price) / 1_000_000
    return round(cost, 6)
