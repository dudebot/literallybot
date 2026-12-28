from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, Iterable, Optional
import time

from genai_prices import Usage, calc_price

ASSUMED_INPUT_USD, ASSUMED_OUTPUT_USD = 5 / 10 ** 6, 30 / 10 ** 6
UNKNOWN_REQUEST_USD = 0.05

REPORTED, ESTIMATED, ASSUMED = "reported", "estimated", "assumed"


def valid_usd(value) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def reported_usd(usage) -> Optional[float]:
    data = usage.model_dump()
    ticks = valid_usd(data.get("cost_in_usd_ticks"))
    if ticks is not None:
        return ticks / 10 ** 10
    cost = valid_usd(data.get("cost"))
    if cost is None or not data.get("is_byok"):
        return cost
    upstream = valid_usd((data.get("cost_details") or {}).get("upstream_inference_cost"))
    return None if upstream is None else cost + upstream


def is_free(model: str, provider_info: Dict) -> bool:
    return model.endswith(":free") or not provider_info.get("requires_api_key", True)


def estimated_usd(record: "UsageRecord", provider_info: Dict) -> Optional[float]:
    base_url = provider_info.get("base_url")
    where = {"provider_api_url": base_url} if base_url else {"provider_id": record.provider}
    usage = Usage(input_tokens=record.prompt_tokens, output_tokens=record.completion_tokens,
                  cache_read_tokens=min(record.prompt_tokens, record.cached_prompt_tokens))
    try:
        return float(calc_price(usage, record.model, **where).total_price) or None
    except (LookupError, ValueError):
        return None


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


def set_cost(record: UsageRecord, provider_info: Dict, reported=None) -> None:
    if reported is not None:
        record.cost_usd, record.cost_source = reported, REPORTED
    elif is_free(record.model, provider_info):
        record.cost_usd, record.cost_source = 0.0, ESTIMATED
    elif not record.total_tokens:
        record.cost_usd, record.cost_source = UNKNOWN_REQUEST_USD, ASSUMED
    else:
        cost, record.cost_source = estimated_usd(record, provider_info), ESTIMATED
        if cost is None:
            cost, record.cost_source = (record.prompt_tokens * ASSUMED_INPUT_USD
                                        + record.completion_tokens * ASSUMED_OUTPUT_USD), ASSUMED
        record.cost_usd = round(cost, 8)


def weakest_source(sources: Iterable[str]) -> Optional[str]:
    return max(sources, key=(REPORTED, ESTIMATED, ASSUMED).index, default=None)
