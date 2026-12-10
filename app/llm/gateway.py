"""Model gateway: one interface over an OpenAI-compatible chat API (DeepSeek).

Responsibilities: streaming, assembling streamed tool-call fragments, retry with backoff on
transient errors, fallback to a secondary model, and token usage accounting.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

import openai
from openai import AsyncOpenAI

from app.core.config import Settings

log = logging.getLogger(__name__)

RETRYABLE = (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string as produced by the model


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cache_hit_tokens: int = 0
    calls: int = 0

    def add(self, other: Usage) -> None:
        for k in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "cache_hit_tokens", "calls"):
            setattr(self, k, getattr(self, k) + getattr(other, k))

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ChatResult:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    model: str = ""
    usage: Usage = field(default_factory=Usage)
    latency_ms: float = 0.0
    first_token_ms: float | None = None

    def to_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            msg["tool_calls"] = [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in self.tool_calls
            ]
            # DeepSeek thinking mode: reasoning must be passed back within a tool-calling turn.
            if self.reasoning:
                msg["reasoning_content"] = self.reasoning
        return msg


@dataclass
class Delta:
    """A streamed piece of the final answer."""
    text: str


class LLM(Protocol):
    def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
               **kw: Any) -> AsyncIterator[Delta | ChatResult]: ...

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                   **kw: Any) -> ChatResult: ...


class LLMGateway:
    def __init__(self, settings: Settings, model: str | None = None, fallback: str | None | bool = True):
        self.s = settings
        self.model = model or settings.llm_model
        self.fallback = settings.llm_fallback_model if fallback is True else (fallback or None)
        self.client = AsyncOpenAI(api_key=settings.deepseek_api_key or "missing", base_url=settings.deepseek_base_url,
                                  timeout=settings.llm_timeout_s, max_retries=0)

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                   **kw: Any) -> ChatResult:
        result = None
        async for item in self.stream(messages, tools, **kw):
            if isinstance(item, ChatResult):
                result = item
        assert result is not None
        return result

    async def stream(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                     **kw: Any) -> AsyncIterator[Delta | ChatResult]:
        models = [self.model] + ([self.fallback] if self.fallback and self.fallback != self.model else [])
        last_err: Exception | None = None
        for model in models:
            for attempt in range(self.s.llm_max_retries + 1):
                emitted = False
                try:
                    async for item in self._stream_once(model, messages, tools, **kw):
                        emitted = emitted or isinstance(item, Delta)
                        yield item
                    return
                except RETRYABLE as e:
                    last_err = e
                    if emitted:  # cannot retry transparently once text reached the user
                        raise
                    wait = min(8.0, 0.5 * 2 ** attempt) + random.random() * 0.3
                    log.warning("LLM %s attempt %d failed: %s; retrying in %.1fs", model, attempt + 1, e, wait)
                    await asyncio.sleep(wait)
            log.error("LLM %s exhausted retries, falling back", model)
        raise RuntimeError(f"all models failed: {last_err}") from last_err

    async def _stream_once(self, model: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                           **kw: Any) -> AsyncIterator[Delta | ChatResult]:
        start = time.perf_counter()
        params: dict[str, Any] = {"model": model, "messages": messages, "stream": True,
                                  "stream_options": {"include_usage": True},
                                  "temperature": kw.pop("temperature", self.s.llm_temperature)}
        if tools:
            params["tools"] = tools
            params["tool_choice"] = kw.pop("tool_choice", "auto")
        params.update(kw)
        stream = await self.client.chat.completions.create(**params)

        res = ChatResult(model=model)
        frags: dict[int, dict[str, str]] = {}
        async for chunk in stream:
            if chunk.usage:
                u = chunk.usage
                details = getattr(u, "completion_tokens_details", None)
                res.usage = Usage(
                    prompt_tokens=u.prompt_tokens, completion_tokens=u.completion_tokens,
                    reasoning_tokens=(getattr(details, "reasoning_tokens", 0) or 0) if details else 0,
                    cache_hit_tokens=getattr(u, "prompt_cache_hit_tokens", 0) or 0, calls=1)
            if not chunk.choices:
                continue
            choice = chunk.choices[0]
            d = choice.delta
            if choice.finish_reason:
                res.finish_reason = choice.finish_reason
            if r := getattr(d, "reasoning_content", None):
                res.reasoning += r
            if d.content:
                if res.first_token_ms is None:
                    res.first_token_ms = (time.perf_counter() - start) * 1000
                res.content += d.content
                yield Delta(d.content)
            for tc in d.tool_calls or []:
                f = frags.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    f["id"] = tc.id
                if tc.function and tc.function.name:
                    f["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    f["arguments"] += tc.function.arguments
        res.tool_calls = [ToolCall(f["id"] or f"call_{i}", f["name"], f["arguments"] or "{}")
                          for i, f in sorted(frags.items())]
        res.latency_ms = (time.perf_counter() - start) * 1000
        yield res


def parse_json_object(text: str) -> dict[str, Any]:
    """Extract the first JSON object from a model response (tolerates ```json fences)."""
    s = text.strip()
    if "```" in s:
        s = s.split("```", 2)[1]
        s = s.removeprefix("json").strip()
    start, end = s.find("{"), s.rfind("}")
    return json.loads(s[start:end + 1])
