"""Async Langfuse v4 sink over standard OpenTelemetry OTLP/HTTP JSON (/api/public/otel/v1/traces)."""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from app.observability.tracer import TraceRecord

log = logging.getLogger(__name__)


def _iso_to_ns(iso_str: str) -> int:
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1_000_000_000)


def _attr(key: str, value: Any) -> dict[str, Any]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, list):
        return {"key": key, "value": {"arrayValue": {"values": [{"stringValue": str(x)} for x in value]}}}
    return {"key": key, "value": {"stringValue": str(value)}}


class LangfuseSink:
    """Exports CareerPilot traces to Langfuse v4 via OpenTelemetry OTLP/HTTP JSON + GenAI conventions."""

    def __init__(self, public_key: str, secret_key: str, host: str = "https://cloud.langfuse.com",
                 timeout_s: float = 15.0):
        self.public_key = public_key
        self.secret_key = secret_key
        self.host = host.rstrip("/")
        self.timeout_s = timeout_s

    @property
    def enabled(self) -> bool:
        return bool(self.public_key and self.secret_key)

    def build_otlp_payload(self, trace: TraceRecord) -> dict[str, Any]:
        """Convert a ``TraceRecord`` into an OTLP/HTTP JSON ``resourceSpans`` payload."""
        trace_id = trace.trace_id.replace("-", "").ljust(32, "0")[:32]
        root_span_id = uuid.uuid5(uuid.NAMESPACE_OID, trace_id).hex[:16]
        t0_ns = _iso_to_ns(trace.created_at)
        t_end_ns = t0_ns + max(1, int(trace.latency_ms * 1_000_000))

        root_attrs = [
            _attr("langfuse.session.id", trace.session_id),
            _attr("langfuse.user.id", trace.user_id),
            _attr("langfuse.trace.name", "careerpilot.chat"),
            _attr("langfuse.trace.input", trace.user_message),
            _attr("langfuse.trace.output", trace.final_preview),
            _attr("langfuse.trace.tags", [f"prompt:{trace.prompt_version}", f"model:{trace.model}"]),
            _attr("langfuse.trace.metadata.steps", trace.steps),
            _attr("langfuse.trace.metadata.saved_tokens", trace.saved_tokens),
            _attr("langfuse.trace.metadata.cost_cny", trace.cost_cny),
            _attr("langfuse.trace.metadata.cache_hit_tokens", trace.cache_hit_tokens),
            _attr("langfuse.trace.metadata.prompt_version", trace.prompt_version),
        ]
        if trace.first_token_ms is not None:
            root_attrs.append(_attr("langfuse.trace.metadata.first_token_ms", trace.first_token_ms))

        otel_spans: list[dict[str, Any]] = [
            {
                "traceId": trace_id,
                "spanId": root_span_id,
                "name": "careerpilot.chat",
                "kind": 2,  # SPAN_KIND_SERVER
                "startTimeUnixNano": str(t0_ns),
                "endTimeUnixNano": str(t_end_ns),
                "attributes": root_attrs,
                "status": {"code": 2, "message": trace.error or "error"} if trace.status != "ok" else {"code": 1},
            }
        ]

        for sp in trace.spans:
            sp_start = t0_ns + max(0, int(sp.offset_ms * 1_000_000))
            sp_end = sp_start + max(1_000, int(sp.duration_ms * 1_000_000))
            obs_type = "generation" if sp.kind == "llm" else ("tool" if sp.kind in {"tool", "rag"} else "span")
            attrs = [
                _attr("langfuse.observation.type", obs_type),
                _attr("careerpilot.span.kind", sp.kind),
                _attr("careerpilot.span.duration_ms", sp.duration_ms),
            ]
            if sp.input_preview:
                attrs.append(_attr("langfuse.observation.input", sp.input_preview))
            if sp.output_preview:
                attrs.append(_attr("langfuse.observation.output", sp.output_preview))
            if sp.kind == "llm":
                attrs.append(_attr("gen_ai.request.model", sp.meta.get("model") or trace.model))
                if "prompt_tokens" in sp.meta:
                    attrs.append(_attr("gen_ai.usage.input_tokens", int(sp.meta["prompt_tokens"])))
                if "completion_tokens" in sp.meta:
                    attrs.append(_attr("gen_ai.usage.output_tokens", int(sp.meta["completion_tokens"])))
            for k, v in sp.meta.items():
                if v is not None and k not in {"model", "prompt_tokens", "completion_tokens"}:
                    attrs.append(_attr(f"langfuse.observation.metadata.{k}", v))

            otel_spans.append({
                "traceId": trace_id,
                "spanId": sp.span_id.replace("-", "").ljust(16, "0")[:16],
                "parentSpanId": root_span_id,
                "name": sp.name,
                "kind": 3,  # SPAN_KIND_CLIENT
                "startTimeUnixNano": str(sp_start),
                "endTimeUnixNano": str(sp_end),
                "attributes": attrs,
                "status": {"code": 2, "message": sp.error or "error"} if sp.status != "ok" else {"code": 1},
            })

        return {
            "resourceSpans": [{
                "resource": {
                    "attributes": [
                        _attr("service.name", "careerpilot"),
                        _attr("service.version", "0.4.0"),
                    ]
                },
                "scopeSpans": [{
                    "scope": {"name": "careerpilot.observability", "version": "0.4.0"},
                    "spans": otel_spans,
                }],
            }]
        }

    async def emit(self, trace: TraceRecord) -> None:
        if not self.enabled:
            return
        url = f"{self.host}/api/public/otel/v1/traces"
        payload = self.build_otlp_payload(trace)
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(url, auth=(self.public_key, self.secret_key), json=payload)
            if resp.status_code not in {200, 201, 202}:
                raise RuntimeError(f"Langfuse OTLP HTTP {resp.status_code}: {resp.text[:200]}")

    async def verify(self) -> dict[str, Any]:
        """Verify credentials against Langfuse /api/public/projects."""
        url = f"{self.host}/api/public/projects"
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.get(url, auth=(self.public_key, self.secret_key))
            return {"ok": resp.status_code == 200, "status": resp.status_code, "host": self.host}
