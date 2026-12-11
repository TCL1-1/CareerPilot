"""Lightweight async Langfuse Cloud sink using the official /api/public/ingestion REST endpoint."""
from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx

from app.observability.tracer import TraceRecord

log = logging.getLogger(__name__)


class LangfuseSink:
    """Sends CareerPilot traces + spans + LLM generations to Langfuse Cloud without heavy SDK bloat."""

    def __init__(self, public_key: str, secret_key: str, host: str = "https://cloud.langfuse.com",
                 timeout_s: float = 10.0):
        self.public_key = public_key
        self.secret_key = secret_key
        self.host = host.rstrip("/")
        self.timeout_s = timeout_s

    @property
    def enabled(self) -> bool:
        return bool(self.public_key and self.secret_key)

    def build_batch(self, trace: TraceRecord) -> list[dict[str, Any]]:
        """Convert a ``TraceRecord`` into Langfuse ingestion batch events."""
        now_iso = trace.created_at.replace("+00:00", "Z")
        if not now_iso.endswith("Z"):
            now_iso += "Z"

        batch: list[dict[str, Any]] = [
            {
                "id": uuid.uuid4().hex,
                "type": "trace-create",
                "timestamp": now_iso,
                "body": {
                    "id": trace.trace_id,
                    "name": "careerpilot.chat",
                    "sessionId": trace.session_id,
                    "userId": trace.user_id,
                    "input": trace.user_message,
                    "output": trace.final_preview,
                    "tags": [f"prompt:{trace.prompt_version}", f"model:{trace.model}"],
                    "metadata": {
                        "steps": trace.steps,
                        "saved_tokens": trace.saved_tokens,
                        "cost_cny": trace.cost_cny,
                        "latency_ms": trace.latency_ms,
                        "first_token_ms": trace.first_token_ms,
                        "status": trace.status,
                        "error": trace.error,
                    },
                },
            }
        ]

        for sp in trace.spans:
            common: dict[str, Any] = {
                "id": sp.span_id,
                "traceId": trace.trace_id,
                "name": sp.name,
                "startTime": sp.start_iso,
                "endTime": sp.end_iso,
                "input": sp.input_preview or None,
                "output": sp.output_preview or None,
                "level": "ERROR" if sp.status != "ok" else "DEFAULT",
                "statusMessage": sp.error,
                "metadata": {"kind": sp.kind, "duration_ms": sp.duration_ms, **sp.meta},
            }
            if sp.kind == "llm":
                common["model"] = sp.meta.get("model") or trace.model
                if "prompt_tokens" in sp.meta or "completion_tokens" in sp.meta:
                    common["usage"] = {
                        "input": int(sp.meta.get("prompt_tokens", 0)),
                        "output": int(sp.meta.get("completion_tokens", 0)),
                        "total": int(sp.meta.get("prompt_tokens", 0)) + int(sp.meta.get("completion_tokens", 0)),
                        "unit": "TOKENS",
                    }
                ev_type = "generation-create"
            else:
                ev_type = "span-create"

            batch.append({"id": uuid.uuid4().hex, "type": ev_type, "timestamp": sp.end_iso, "body": common})
        return batch

    async def emit(self, trace: TraceRecord) -> None:
        if not self.enabled:
            return
        url = f"{self.host}/api/public/ingestion"
        payload = {"batch": self.build_batch(trace)}
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.post(url, auth=(self.public_key, self.secret_key), json=payload)
            if resp.status_code not in {200, 201, 207}:
                raise RuntimeError(f"Langfuse ingestion HTTP {resp.status_code}: {resp.text[:200]}")
            data = resp.json()
            if errs := data.get("errors"):
                log.warning("Langfuse ingestion partial errors: %s", errs[:2])

    async def verify(self) -> dict[str, Any]:
        """Verify credentials against Langfuse /api/public/projects."""
        url = f"{self.host}/api/public/projects"
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            resp = await client.get(url, auth=(self.public_key, self.secret_key))
            return {"ok": resp.status_code == 200, "status": resp.status_code, "host": self.host}
