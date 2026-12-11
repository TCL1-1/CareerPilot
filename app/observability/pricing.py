"""Transparent token-to-CNY cost estimation for LLM calls (cache-hit aware)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPrice:
    """CNY per 1,000,000 tokens."""
    input_miss_cny: float
    input_hit_cny: float
    output_cny: float


# Reference pricing table (CNY / 1M tokens, DeepSeek API standard tiers).
# Used for relative cost tracking across runs & observability dashboards.
MODEL_PRICES: dict[str, ModelPrice] = {
    "deepseek-flash": ModelPrice(input_miss_cny=2.0, input_hit_cny=0.2, output_cny=3.0),
    "deepseek-chat": ModelPrice(input_miss_cny=2.0, input_hit_cny=0.2, output_cny=3.0),
    "deepseek-v4-pro": ModelPrice(input_miss_cny=4.0, input_hit_cny=1.0, output_cny=16.0),
    "deepseek-reasoner": ModelPrice(input_miss_cny=4.0, input_hit_cny=1.0, output_cny=16.0),
}
DEFAULT_PRICE = ModelPrice(input_miss_cny=2.0, input_hit_cny=0.2, output_cny=3.0)


def estimate_cost_cny(
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cache_hit_tokens: int = 0,
) -> float:
    price = MODEL_PRICES.get(model, DEFAULT_PRICE)
    hit = max(0, min(cache_hit_tokens, prompt_tokens))
    miss = max(0, prompt_tokens - hit)
    cost = (
        miss * price.input_miss_cny
        + hit * price.input_hit_cny
        + max(0, completion_tokens) * price.output_cny
    ) / 1_000_000.0
    return round(cost, 6)
