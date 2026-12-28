from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional
import time

_USD_PER_MTOK: Dict[str, Dict[str, tuple]] = {
    "openai": {
        "gpt-5.5": (5.00, 5.00, 30.00),
        "gpt-5.4": (2.50, 2.50, 15.00),
        "gpt-5.4-mini": (0.75, 0.75, 4.50),
        "gpt-5.4-nano": (0.20, 0.20, 1.25),
    },
    "anthropic": {
        "claude-sonnet-5": (3.00, 3.00, 15.00),
        "claude-haiku-4-5": (1.00, 1.00, 5.00),
        "claude-opus-4-8": (5.00, 5.00, 25.00),
    },
    "xai": {
        "grok-4.7": (2.00, 0.50, 6.00),
        "grok-4.6": (2.00, 0.50, 6.00),
        "grok-4.5": (2.00, 0.30, 6.00),
        "grok-4.3": (1.25, 0.20, 2.50),
        "grok-4.20": (1.25, 0.20, 2.50),
        "grok-4-fast": (0.20, 0.20, 0.50),
    },
}
_FREE = (0.0, 0.0, 0.0)
_HIGHEST = tuple(max(prices[i] for models in _USD_PER_MTOK.values() for prices in models.values())
                 for i in range(3))
UNKNOWN_REQUEST_USD = 0.05

REPORTED, ESTIMATED, ASSUMED = "reported", "estimated", "assumed"


def valid_usd(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def configured_prices(model_info) -> Optional[tuple]:
    try:
        prompt = float(model_info["cost_per_mtok_input"])
        completion = float(model_info["cost_per_mtok_output"])
        ratio = float(model_info.get("cache_input_ratio", 0.10))
    except (KeyError, TypeError, ValueError):
        return None
    prices = (prompt, prompt * ratio, completion)
    return prices if all(valid_usd(price) is not None for price in prices) else None


def token_prices(provider: str, model: str, model_info=None) -> Optional[tuple]:
    configured = configured_prices(model_info or {})
    if configured is not None:
        return configured
    if provider == "ollama" or (provider == "openrouter" and model.endswith(":free")):
        return _FREE
    matches = [known for known in _USD_PER_MTOK.get(provider, {}) if model == known
               or model.startswith(known) and re.match(r"-(\d|latest)", model[len(known):])]
    return _USD_PER_MTOK[provider][max(matches, key=len)] if matches else None


def is_free(provider: str, model: str, model_info=None) -> bool:
    prices = token_prices(provider, model, model_info)
    return prices is not None and not any(prices)


@dataclass
class UsageRecord:
    provider: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float = UNKNOWN_REQUEST_USD
    cost_source: str = ASSUMED
    timestamp: float = field(default_factory=time.time)
    tool_calls: int = 0
    cached_prompt_tokens: int = 0
    reasoning_tokens: int = 0
    requests: int = 1


def set_cost(record: UsageRecord, model_info=None, reported=None) -> None:
    if reported is not None:
        record.cost_usd, record.cost_source = reported, REPORTED
        return
    prices = token_prices(record.provider, record.model, model_info)
    record.cost_source = ASSUMED if prices is None else ESTIMATED
    if prices is None:
        prices = _HIGHEST
    if any(prices) and not record.total_tokens:
        record.cost_usd, record.cost_source = UNKNOWN_REQUEST_USD, ASSUMED
        return
    prompt_price, cached_price, completion_price = prices
    cached = max(0, min(record.prompt_tokens, record.cached_prompt_tokens))
    cost = ((record.prompt_tokens - cached) * prompt_price
            + cached * cached_price
            + record.completion_tokens * completion_price) / 1_000_000
    if (record.provider == "xai" and record.prompt_tokens >= 200_000
            and configured_prices(model_info or {}) is None):
        cost *= 2
    record.cost_usd = round(cost, 8)


def weakest_source(sources: Iterable[str]) -> Optional[str]:
    return max(sources, key=(REPORTED, ESTIMATED, ASSUMED).index, default=None)
