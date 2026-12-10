"""FastAPI app: chat over Server-Sent Events + a few read endpoints for the UI."""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agent import Agent, AgentConfig, RunStats
from app.core.config import get_settings
from app.llm import LLMGateway
from app.store import DocumentStore
from app.tools import ToolContext, default_registry


@dataclass
class Session:
    ctx: ToolContext
    history: list[dict[str, Any]] = field(default_factory=list)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = None
    resume_id: str | None = None


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="CareerPilot API", version="0.1.0")
    docs = DocumentStore(s.data_dir)
    agent = Agent(LLMGateway(s), default_registry(),
                  AgentConfig(max_steps=s.agent_max_steps, tool_timeout_s=s.tool_timeout_s,
                              tool_result_max_chars=s.tool_result_max_chars, prompt_version=s.prompt_version))
    sessions: dict[str, Session] = {}  # stage 1: in-memory (ADR-0007)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "model": s.llm_model, "prompt_version": s.prompt_version}

    @app.get("/api/resumes")
    def resumes() -> list[dict[str, str]]:
        return [{"id": d.id, "title": d.title} for d in docs.resumes.values()]

    @app.get("/api/jobs")
    def jobs() -> list[dict[str, str]]:
        return [{"id": d.id, "title": d.title} for d in docs.jobs.values()]

    @app.get("/api/sessions/{session_id}/applications")
    def applications(session_id: str) -> list[dict[str, Any]]:
        if session_id not in sessions:
            raise HTTPException(404, "session not found")
        return [asdict(a) for a in sessions[session_id].ctx.applications.items]

    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> EventSourceResponse:
        sid = req.session_id or uuid.uuid4().hex
        sess = sessions.get(sid)
        if sess is None:
            sess = sessions[sid] = Session(ToolContext(session_id=sid, docs=docs))
        if req.resume_id:
            sess.ctx.resume_id = req.resume_id

        async def events():
            yield {"event": "session", "data": json.dumps({"session_id": sid})}
            stats = RunStats()
            async for ev in agent.run(sess.history, req.message, sess.ctx, stats):
                yield {"event": ev.type, "data": json.dumps(ev.data, ensure_ascii=False, default=str)}
            yield {"event": "done", "data": json.dumps({
                "steps": stats.steps, "latency_ms": round(stats.latency_ms),
                "first_token_ms": round(stats.first_token_ms) if stats.first_token_ms else None,
                "tokens": stats.usage.total_tokens})}

        return EventSourceResponse(events(), ping=15)

    return app


app = create_app()
