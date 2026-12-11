"""Lightweight vendor-neutral tracing (traces + nested span waterfall) with pluggable sinks."""
from __future__ import annotations

import logging
import statistics
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from app.observability.pricing import estimate_cost_cny

log = logging.getLogger(__name__)

SpanKind = Literal["llm", "tool", "rag", "context", "memory", "agent"]


@dataclass
class SpanRecord:
    span_id: str
    name: str
    kind: SpanKind
    offset_ms: float  # ms since trace start (for waterfall rendering)
    duration_ms: float
    start_iso: str
    end_iso: str
    status: str = "ok"
    error: str | None = None
    input_preview: str = ""
    output_preview: str = ""
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TraceRecord:
    trace_id: str
    session_id: str
    user_id: str = "default"
    model: str = ""
    prompt_version: str = ""
    user_message: str = ""
    final_preview: str = ""
    status: str = "ok"
    error: str | None = None
    steps: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cache_hit_tokens: int = 0
    saved_tokens: int = 0
    cost_cny: float = 0.0
    latency_ms: float = 0.0
    first_token_ms: float | None = None
    spans: list[SpanRecord] = field(default_factory=list)
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds"))

    def to_dict(self, include_spans: bool = True) -> dict[str, Any]:
        d = asdict(self)
        if not include_spans:
            d["span_count"] = len(self.spans)
            d.pop("spans", None)
        return d


class TraceSink(Protocol):
    async def emit(self, trace: TraceRecord) -> None: ...


class TraceStore(Protocol):
    def save_trace(self, trace: TraceRecord) -> None: ...
    def list_traces(self, limit: int = 30, session_id: str | None = None) -> list[TraceRecord]: ...
    def get_trace(self, trace_id: str) -> TraceRecord | None: ...


class InMemoryTraceStore:
    def __init__(self, max_items: int = 500):
        self._items: dict[str, TraceRecord] = {}
        self._order: list[str] = []
        self._max_items = max_items

    def save_trace(self, trace: TraceRecord) -> None:
        if trace.trace_id not in self._items:
            self._order.append(trace.trace_id)
        self._items[trace.trace_id] = trace
        while len(self._order) > self._max_items:
            old = self._order.pop(0)
            self._items.pop(old, None)

    def list_traces(self, limit: int = 30, session_id: str | None = None) -> list[TraceRecord]:
        items = [self._items[tid] for tid in reversed(self._order) if tid in self._items]
        if session_id:
            items = [t for t in items if t.session_id == session_id]
        return items[:limit]

    def get_trace(self, trace_id: str) -> TraceRecord | None:
        return self._items.get(trace_id)


class StoreSink:
    """Adapter that persists traces into any TraceStore (PGStore or InMemoryTraceStore)."""

    def __init__(self, store: TraceStore):
        self.store = store

    async def emit(self, trace: TraceRecord) -> None:
        self.store.save_trace(trace)


def _preview(val: Any, limit: int = 300) -> str:
    if val is None:
        return ""
    text = val if isinstance(val, str) else str(val)
    return text[:limit] + ("…" if len(text) > limit else "")


class TraceContext:
    """Collects spans during a single user turn and finalizes a ``TraceRecord``."""

    def __init__(
        self,
        session_id: str,
        user_message: str,
        *,
        user_id: str = "default",
        model: str = "",
        prompt_version: str = "",
        trace_id: str | None = None,
    ):
        self.trace_id = trace_id or uuid.uuid4().hex
        self.session_id = session_id
        self.user_id = user_id
        self.model = model
        self.prompt_version = prompt_version
        self.user_message = user_message
        self._t0 = time.perf_counter()
        self.created_at = datetime.now(UTC).isoformat(timespec="seconds")
        self.spans: list[SpanRecord] = []

    @contextmanager
    def span(self, name: str, kind: SpanKind, input_data: Any = None, meta: dict[str, Any] | None = None):
        offset_ms = (time.perf_counter() - self._t0) * 1000
        start_iso = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        t_start = time.perf_counter()
        rec = SpanRecord(
            span_id=uuid.uuid4().hex[:16],
            name=name,
            kind=kind,
            offset_ms=round(offset_ms, 1),
            duration_ms=0.0,
            start_iso=start_iso,
            end_iso=start_iso,
            input_preview=_preview(input_data),
            meta=dict(meta or {}),
        )
        try:
            yield rec
        except Exception as e:
            rec.status = "error"
            rec.error = f"{type(e).__name__}: {e}"
            raise
        finally:
            rec.duration_ms = round((time.perf_counter() - t_start) * 1000, 1)
            rec.end_iso = datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            self.spans.append(rec)

    def add_span(
        self,
        name: str,
        kind: SpanKind,
        *,
        duration_ms: float,
        offset_ms: float | None = None,
        status: str = "ok",
        error: str | None = None,
        input_data: Any = None,
        output_data: Any = None,
        meta: dict[str, Any] | None = None,
    ) -> SpanRecord:
        now = datetime.now(UTC)
        end_iso = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        default_off = max(0.0, (time.perf_counter() - self._t0) * 1000 - duration_ms)
        off = round(offset_ms if offset_ms is not None else default_off, 1)
        rec = SpanRecord(
            span_id=uuid.uuid4().hex[:16],
            name=name,
            kind=kind,
            offset_ms=off,
            duration_ms=round(duration_ms, 1),
            start_iso=end_iso,
            end_iso=end_iso,
            status=status,
            error=error,
            input_preview=_preview(input_data),
            output_preview=_preview(output_data),
            meta=dict(meta or {}),
        )
        self.spans.append(rec)
        return rec

    def finalize(
        self,
        *,
        final_answer: str = "",
        status: str = "ok",
        error: str | None = None,
        steps: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_tokens: int = 0,
        cache_hit_tokens: int = 0,
        saved_tokens: int = 0,
        first_token_ms: float | None = None,
    ) -> TraceRecord:
        latency_ms = round((time.perf_counter() - self._t0) * 1000, 1)
        cost = estimate_cost_cny(self.model, prompt_tokens, completion_tokens, cache_hit_tokens)
        return TraceRecord(
            trace_id=self.trace_id,
            session_id=self.session_id,
            user_id=self.user_id,
            model=self.model,
            prompt_version=self.prompt_version,
            user_message=_preview(self.user_message, 500),
            final_preview=_preview(final_answer, 500),
            status=status,
            error=error,
            steps=steps,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            reasoning_tokens=reasoning_tokens,
            cache_hit_tokens=cache_hit_tokens,
            saved_tokens=saved_tokens,
            cost_cny=cost,
            latency_ms=latency_ms,
            first_token_ms=round(first_token_ms, 1) if first_token_ms is not None else None,
            spans=list(self.spans),
            created_at=self.created_at,
        )


class Tracer:
    """Fan-out dispatcher sending finished traces to all configured sinks (PG + Langfuse)."""

    def __init__(self, sinks: list[TraceSink] | None = None):
        self.sinks: list[TraceSink] = list(sinks or [])

    async def emit(self, trace: TraceRecord) -> None:
        for sink in self.sinks:
            try:
                await sink.emit(trace)
            except Exception as e:  # noqa: BLE001 - observability must never crash user traffic
                log.warning("trace sink %s failed: %s", type(sink).__name__, e)


def summarize_traces(traces: list[TraceRecord]) -> dict[str, Any]:
    if not traces:
        return {
            "total_requests": 0, "error_rate": 0.0, "total_tokens": 0, "total_saved_tokens": 0,
            "cache_hit_rate": 0.0, "total_cost_cny": 0.0, "avg_cost_cny": 0.0,
            "latency_p50_ms": 0.0, "latency_p95_ms": 0.0, "avg_steps": 0.0,
        }
    lats = sorted(t.latency_ms for t in traces)

    def pct(p: float) -> float:
        idx = (len(lats) - 1) * p
        lo, hi = int(idx), min(int(idx) + 1, len(lats) - 1)
        return round(lats[lo] + (lats[hi] - lats[lo]) * (idx - lo), 1)

    tot_prompt = sum(t.prompt_tokens for t in traces)
    tot_comp = sum(t.completion_tokens for t in traces)
    tot_cache = sum(t.cache_hit_tokens for t in traces)
    tot_cost = sum(t.cost_cny for t in traces)
    return {
        "total_requests": len(traces),
        "error_rate": round(sum(t.status != "ok" for t in traces) / len(traces), 4),
        "total_tokens": tot_prompt + tot_comp,
        "total_saved_tokens": sum(t.saved_tokens for t in traces),
        "cache_hit_rate": round(tot_cache / tot_prompt, 4) if tot_prompt else 0.0,
        "total_cost_cny": round(tot_cost, 5),
        "avg_cost_cny": round(tot_cost / len(traces), 5),
        "latency_p50_ms": pct(0.5),
        "latency_p95_ms": pct(0.95),
        "avg_steps": round(statistics.mean(t.steps for t in traces), 2),
    }
