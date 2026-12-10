"""FastAPI app: SSE chat, resume upload/parsing (US-12), job import & filtered search (US-13/14)."""
from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agent import Agent, AgentConfig, RunStats
from app.core.config import get_settings
from app.llm import LLMGateway
from app.rag import (
    InMemoryChunkBackend,
    InMemoryJobBackend,
    JobFilter,
    JobRecord,
    JobRetriever,
    KnowledgeRetriever,
    QueryRewriter,
    SiliconFlowClient,
    chunk_markdown,
    infer_job_fields,
    mask_pii,
    parse_document,
)
from app.rag.indexer import load_all_jobs, load_kb_documents
from app.rag.retriever import IndexedChunk
from app.store import Document, DocumentStore
from app.tools import ToolContext, default_registry

log = logging.getLogger(__name__)


@dataclass
class Session:
    ctx: ToolContext
    history: list[dict[str, Any]] = field(default_factory=list)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = None
    resume_id: str | None = None


class ImportJobRequest(BaseModel):
    raw_text: str = Field(min_length=10, max_length=15000)
    title: str | None = None
    company: str | None = None
    city: str | None = None
    job_type: Literal["全职", "实习", "兼职"] | None = None
    category: str | None = None


def _build_in_memory_kb(kb_dirs) -> InMemoryChunkBackend:
    chunks: list[IndexedChunk] = []
    for d in load_kb_documents(kb_dirs):
        for c in chunk_markdown(d.id, d.title, d.content):
            chunks.append(IndexedChunk(f"{d.id}#{c.chunk_index}", d.id, d.title, c.heading, c.chunk_index, c.content))
    return InMemoryChunkBackend({"markdown": chunks})


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="CareerPilot API", version="0.2.0")
    docs = DocumentStore(s.data_dir)
    llm = LLMGateway(s)

    # Optional Stage-2 backends: PostgreSQL + pgvector and SiliconFlow Embedding/Rerank
    pg = None
    if s.database_url:
        try:
            from app.store.pg import PGStore

            pg = PGStore(s.database_url)
            log.info("Connected to PostgreSQL + pgvector")
        except Exception as e:  # noqa: BLE001
            log.warning("PostgreSQL unavailable (%s); running in in-memory mode", e)

    sf = SiliconFlowClient(s) if s.siliconflow_api_key else None
    kb_backend = pg if pg is not None else _build_in_memory_kb([s.data_dir / "kb", s.kb_dir])
    job_store = None if pg is not None else InMemoryJobBackend(load_all_jobs(s.data_dir / "jobs", s.seed_jobs_path))
    job_backend = pg if pg is not None else job_store

    rewriter = QueryRewriter(llm) if s.rag_query_rewrite else None
    kb_retriever = KnowledgeRetriever(
        kb_backend, embedder=sf, reranker=sf, rewriter=rewriter,
        default_mode=s.rag_mode, default_strategy=s.rag_chunk_strategy, query_rewrite=s.rag_query_rewrite,  # type: ignore[arg-type]
    )
    job_retriever = JobRetriever(job_backend, embedder=sf, reranker=sf, default_mode=s.rag_mode)  # type: ignore[arg-type]

    agent = Agent(llm, default_registry(),
                  AgentConfig(max_steps=s.agent_max_steps, tool_timeout_s=s.tool_timeout_s,
                              tool_result_max_chars=s.tool_result_max_chars, prompt_version=s.prompt_version))
    sessions: dict[str, Session] = {}

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": s.llm_model,
            "prompt_version": s.prompt_version,
            "storage": "postgres" if pg else "memory",
            "rag_mode": s.rag_mode if sf else "bm25",
        }

    @app.get("/api/resumes")
    def resumes() -> list[dict[str, str]]:
        if pg:
            rows = pg.list_resumes()
            if rows:
                return rows
        return [{"id": d.id, "title": d.title} for d in docs.resumes.values()]

    @app.post("/api/resumes/upload")
    async def upload_resume(
        file: UploadFile = File(...),  # noqa: B008
        mask_pii_flag: bool = Form(True, alias="mask_pii"),
    ) -> dict[str, Any]:
        data = await file.read()
        if len(data) > 5 * 1024 * 1024:
            raise HTTPException(413, "文件不能超过 5MB")
        try:
            raw_text = parse_document(file.filename or "resume.txt", data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

        final_text = mask_pii(raw_text) if mask_pii_flag else raw_text
        first_line = next((ln.lstrip("# ").strip() for ln in final_text.splitlines() if ln.strip()), "我的简历")
        title = first_line[:30]
        rid = f"u_{uuid.uuid4().hex[:6]}"
        vec = (await sf.embed([final_text[:6000]]))[0] if sf else None

        if pg:
            pg.upsert_resume(rid, title, raw_text, filename=file.filename,
                             masked_content=final_text if mask_pii_flag else None, embedding=vec)
        docs.resumes[rid] = Document(rid, "resume", title, final_text)
        return {"id": rid, "title": title, "filename": file.filename, "masked": mask_pii_flag,
                "chars": len(final_text), "preview": final_text[:300]}

    @app.get("/api/jobs")
    def jobs(
        city: str | None = None,
        job_type: str | None = None,
        category: str | None = None,
        min_salary_k: float | None = None,
    ) -> list[dict[str, Any]]:
        flt = JobFilter(city=city, job_type=job_type, category=category, min_salary_k=min_salary_k)
        matched = job_backend.filter_jobs(flt)
        return [j.summary_dict() for j in matched]

    @app.post("/api/jobs/import")
    async def import_job(req: ImportJobRequest) -> dict[str, Any]:
        info = infer_job_fields(req.raw_text)
        jid = f"u_{uuid.uuid4().hex[:8]}"
        rec = JobRecord(
            id=jid,
            title=req.title or info["title"],
            company=req.company or info["company"],
            city=req.city or info["city"],
            job_type=req.job_type or info["job_type"],
            category=req.category or info["category"],
            content=req.raw_text.strip(),
            salary_min_k=info["salary_min_k"],
            salary_max_k=info["salary_max_k"],
            salary_months=info["salary_months"],
            daily_wage=info["daily_wage"],
            education=info["education"],
            min_years=info["min_years"],
            max_years=info["max_years"],
            source="user_import",
        )
        if sf:
            embed_text = f"{rec.title} | {rec.company} | {rec.city} | {rec.job_type} | {rec.category}\n{rec.content}"
            rec.embedding = (await sf.embed([embed_text]))[0]
        if pg:
            pg.upsert_job(rec)
        if job_store:
            job_store.upsert(rec)
        docs.jobs[jid] = Document(jid, "job", rec.title, rec.content)
        return {"job": rec.summary_dict()}

    @app.get("/api/sessions/{session_id}/applications")
    def applications(session_id: str) -> list[dict[str, Any]]:
        if pg:
            return [asdict(a) for a in pg.list_applications(session_id)]
        if session_id not in sessions:
            raise HTTPException(404, "session not found")
        return [asdict(a) for a in sessions[session_id].ctx.applications.items]

    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> EventSourceResponse:
        sid = req.session_id or uuid.uuid4().hex
        sess = sessions.get(sid)
        if sess is None:
            ctx = ToolContext(
                session_id=sid, docs=docs, kb_retriever=kb_retriever, job_retriever=job_retriever,
                job_store=job_store, pg=pg, embedder=sf,
            )
            sess = sessions[sid] = Session(ctx)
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
