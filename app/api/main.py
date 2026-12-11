"""FastAPI app: SSE chat, HITL resume, MCP tools, orchestration modes, RAG, memory & tracing."""
from __future__ import annotations

import asyncio
import json
import logging
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Any, Literal

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from app.agent import (
    Agent,
    AgentConfig,
    CheckpointStore,
    GroundingReflector,
    InMemoryCheckpointStore,
    LangGraphAgent,
    PlanAndExecuteAgent,
    RedisCheckpointStore,
    RunStats,
    SupervisorAgent,
)
from app.context import ContextBudget, ContextManager
from app.core.config import ROOT, get_settings
from app.guardrails import QuotaLimiter
from app.llm import LLMGateway, SemanticCache
from app.memory import (
    InMemoryMemoryBackend,
    InMemorySessionStore,
    MemoryManager,
    RedisSessionStore,
    SessionData,
    SessionStore,
)
from app.observability import (
    InMemoryTraceStore,
    LangfuseSink,
    StoreSink,
    TraceContext,
    Tracer,
    TraceSink,
    TraceStore,
    summarize_traces,
)
from app.rag import (
    IndexedChunk,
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
from app.store import ApplicationStore, Document, DocumentStore, ReminderStore
from app.tools import (
    MCPStdioClient,
    ToolContext,
    default_career_mcp_command,
    default_registry,
    mount_mcp_server,
)

log = logging.getLogger(__name__)

AgentMode = Literal["react", "auto", "plan", "supervisor", "langgraph"]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    session_id: str | None = None
    user_id: str = "default"
    resume_id: str | None = None
    mode: AgentMode | None = None


class ResumeRequest(BaseModel):
    checkpoint_id: str = Field(min_length=1)
    session_id: str | None = None
    approved: bool = True
    reason: str | None = None
    edited_arguments: dict[str, Any] | None = None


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
    docs = DocumentStore(s.data_dir)
    llm = LLMGateway(s)
    registry = default_registry()
    mcp_client: MCPStdioClient | None = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal mcp_client
        if s.mcp_enabled:
            try:
                mcp_client = MCPStdioClient(default_career_mcp_command(ROOT))
                mounted = await mount_mcp_server(registry, mcp_client)
                log.info("Mounted MCP tools: %s", mounted)
            except Exception as e:  # noqa: BLE001
                log.warning("MCP server startup failed (%s); continuing with built-in tools only", e)
                mcp_client = None
        try:
            yield
        finally:
            if mcp_client is not None:
                await mcp_client.close()

    app = FastAPI(title="CareerPilot API", version="0.6.0", lifespan=lifespan)

    # PostgreSQL + pgvector
    pg = None
    if s.database_url:
        try:
            from app.store.pg import PGStore

            pg = PGStore(s.database_url)
            log.info("Connected to PostgreSQL + pgvector")
        except Exception as e:  # noqa: BLE001
            log.warning("PostgreSQL unavailable (%s); running in in-memory mode", e)

    # Redis short-term session & HITL checkpoint stores (fall back to in-memory)
    session_store: SessionStore
    checkpoint_store: CheckpointStore
    session_backend_name = "memory"
    if s.redis_url:
        try:
            session_store = RedisSessionStore(s.redis_url, ttl_s=s.session_ttl_s)
            checkpoint_store = RedisCheckpointStore(s.redis_url, ttl_s=s.checkpoint_ttl_s)
            session_backend_name = "redis"
            log.info("Connected to Redis session & checkpoint store")
        except Exception as e:  # noqa: BLE001
            log.warning("Redis unavailable (%s); using in-memory session & checkpoint store", e)
            session_store = InMemorySessionStore()
            checkpoint_store = InMemoryCheckpointStore()
    else:
        session_store = InMemorySessionStore()
        checkpoint_store = InMemoryCheckpointStore()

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

    # Stage 3: Context manager + Long-term memory manager
    context_mgr = ContextManager(
        llm=llm,
        budget=ContextBudget(
            max_context_tokens=s.context_max_tokens,
            recent_turns=s.context_recent_turns,
            fold_old_tools=s.context_fold_old_tools,
            enable_summary=s.context_enable_summary,
        ),
    )
    mem_backend = pg if pg is not None else InMemoryMemoryBackend()
    memory_mgr = MemoryManager(mem_backend, llm=llm, embedder=sf)

    # Stage 4: Dual-sink observability (PostgreSQL/memory always-on + optional Langfuse Cloud)
    trace_store: TraceStore = pg if pg is not None else InMemoryTraceStore()
    sinks: list[TraceSink] = [StoreSink(trace_store)]
    langfuse_sink = LangfuseSink(s.langfuse_public_key, s.langfuse_secret_key, s.langfuse_host)
    if langfuse_sink.enabled:
        sinks.append(langfuse_sink)
        log.info("Langfuse Cloud tracing enabled (%s)", s.langfuse_host)
    tracer = Tracer(sinks)

    # Stage 6: Guardrails quota limiter & Redis Exact + Semantic Cache
    quota_limiter = QuotaLimiter(
        rpm_limit=s.rate_limit_rpm,
        daily_token_limit=s.daily_token_budget,
        redis_url=s.redis_url,
    )
    semantic_cache = (
        SemanticCache(
            embed_fn=(sf.embed if sf is not None else None),
            redis_url=s.redis_url,
            similarity_threshold=s.semantic_cache_threshold,
            ttl_s=s.semantic_cache_ttl_s,
            enable_semantic=(sf is not None),
        )
        if s.semantic_cache_enabled
        else None
    )

    # Stage 5: Orchestrators (ReAct + HITL + Reflection, Plan-and-Execute, Supervisor, LangGraph)
    agent_cfg = AgentConfig(
        max_steps=s.agent_max_steps,
        tool_timeout_s=s.tool_timeout_s,
        tool_result_max_chars=s.tool_result_max_chars,
        prompt_version=s.prompt_version,
        enable_hitl=s.agent_enable_hitl,
        enable_reflection=s.agent_enable_reflection,
        enable_guardrails=s.guardrails_enabled,
        mask_output_pii=s.guardrails_mask_output_pii,
    )
    reflector = GroundingReflector(llm)
    base_agent = Agent(
        llm, registry, agent_cfg,
        context_manager=context_mgr,
        checkpoint_store=checkpoint_store,
        reflector=reflector,
        semantic_cache=semantic_cache,
    )
    engines: dict[str, Any] = {
        "react": base_agent,
        "auto": PlanAndExecuteAgent(llm, base_agent, auto_only=True),
        "plan": PlanAndExecuteAgent(llm, base_agent, auto_only=False),
        "supervisor": SupervisorAgent(llm, base_agent),
        "langgraph": LangGraphAgent(llm, registry, agent_cfg, context_manager=context_mgr),
    }
    checkpoint_engines: dict[str, str] = {}

    in_mem_apps: dict[str, ApplicationStore] = {}
    in_mem_rems: dict[str, ReminderStore] = {}
    bg_tasks: set[asyncio.Task[Any]] = set()

    def _build_ctx(sid: str, sess: SessionData, recalled_facts: list[str]) -> ToolContext:
        return ToolContext(
            session_id=sid,
            docs=docs,
            applications=in_mem_apps.setdefault(sid, ApplicationStore()),
            reminders=in_mem_rems.setdefault(sid, ReminderStore()),
            resume_id=sess.resume_id,
            user_facts=recalled_facts,
            kb_retriever=kb_retriever,
            job_retriever=job_retriever,
            job_store=job_store,
            pg=pg,
            embedder=sf,
        )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "model": s.llm_model,
            "prompt_version": s.prompt_version,
            "agent_mode": s.agent_mode,
            "hitl_enabled": s.agent_enable_hitl,
            "reflection_enabled": s.agent_enable_reflection,
            "guardrails_enabled": s.guardrails_enabled,
            "semantic_cache_enabled": semantic_cache is not None,
            "semantic_cache_backend": semantic_cache.backend if semantic_cache else None,
            "quota_backend": quota_limiter.backend,
            "mcp_tools": registry.names_by_source("mcp"),
            "storage": "postgres" if pg else "memory",
            "session_store": session_backend_name,
            "rag_mode": s.rag_mode if sf else "bm25",
            "context_max_tokens": s.context_max_tokens,
            "langfuse_enabled": langfuse_sink.enabled,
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

    @app.get("/api/memories")
    def list_memories(user_id: str = "default", status: str = "active") -> list[dict[str, Any]]:
        return [m.to_dict() for m in mem_backend.list_memories(user_id, status=status)]

    @app.delete("/api/memories/{memory_id}")
    def delete_memory(memory_id: int) -> dict[str, Any]:
        if not mem_backend.delete_memory(memory_id):
            raise HTTPException(404, "memory not found")
        return {"deleted": memory_id}

    @app.get("/api/traces")
    def list_traces(limit: int = 30, session_id: str | None = None) -> list[dict[str, Any]]:
        limit = max(1, min(limit, 100))
        return [t.to_dict(include_spans=False) for t in trace_store.list_traces(limit=limit, session_id=session_id)]

    @app.get("/api/traces/summary")
    def traces_summary(limit: int = 200) -> dict[str, Any]:
        return {
            **summarize_traces(trace_store.list_traces(limit=limit)),
            "langfuse_enabled": langfuse_sink.enabled,
            "langfuse_host": s.langfuse_host if langfuse_sink.enabled else None,
        }

    @app.get("/api/traces/{trace_id}")
    def get_trace(trace_id: str) -> dict[str, Any]:
        t = trace_store.get_trace(trace_id)
        if t is None:
            raise HTTPException(404, "trace not found")
        return t.to_dict(include_spans=True)

    @app.get("/api/sessions/{session_id}/applications")
    def applications(session_id: str) -> list[dict[str, Any]]:
        if pg:
            return [asdict(a) for a in pg.list_applications(session_id)]
        if session_id not in in_mem_apps:
            raise HTTPException(404, "session not found")
        return [asdict(a) for a in in_mem_apps[session_id].items]

    @app.get("/api/sessions/{session_id}/reminders")
    def reminders(session_id: str) -> list[dict[str, Any]]:
        if pg:
            return [asdict(r) for r in pg.list_reminders(session_id)] if hasattr(pg, "list_reminders") else []
        if session_id not in in_mem_rems:
            return []
        return [asdict(r) for r in in_mem_rems[session_id].items]

    @app.get("/api/cache/stats")
    def cache_stats() -> dict[str, Any]:
        if semantic_cache is None:
            return {"enabled": False}
        return {"enabled": True, "backend": semantic_cache.backend, **semantic_cache.stats.to_dict()}

    @app.post("/api/cache/clear")
    def clear_cache() -> dict[str, Any]:
        if semantic_cache is not None:
            semantic_cache.clear()
        return {"cleared": True}

    @app.get("/api/quota")
    def quota_status(user_id: str = "default") -> dict[str, Any]:
        return quota_limiter.summary(user_id)

    @app.post("/api/chat")
    async def chat(req: ChatRequest) -> EventSourceResponse:
        if s.guardrails_enabled:
            q = quota_limiter.check_and_consume_request(req.user_id)
            if not q.allowed:
                raise HTTPException(429, q.reason or "请求超出速率或每日 Token 预算限制")
        sid = req.session_id or uuid.uuid4().hex
        sess = session_store.get(sid) or SessionData(session_id=sid, user_id=req.user_id)
        if req.resume_id:
            sess.resume_id = req.resume_id
        mode = req.mode or s.agent_mode
        engine = engines.get(mode, base_agent)

        trace_ctx = TraceContext(
            sid, req.message, user_id=sess.user_id, model=s.llm_model, prompt_version=s.prompt_version
        )
        with trace_ctx.span("memory.recall", "memory", input_data=req.message) as sp:
            recalled = await memory_mgr.recall(sess.user_id, req.message, top_k=s.memory_recall_top_k)
            sp.meta["recalled_count"] = len(recalled)
            sp.output_preview = " | ".join(m.content for m in recalled)[:300]

        ctx = _build_ctx(sid, sess, [m.content for m in recalled])

        async def _post_turn_bg(uid: str, u_msg: str, a_msg: str, rec) -> None:
            try:
                if a_msg:
                    with trace_ctx.span("memory.consolidate", "memory") as sp:
                        ops = await memory_mgr.extract_and_consolidate(uid, u_msg, a_msg)
                        sp.meta["ops"] = [o.get("op") for o in ops]
                    rec.spans = list(trace_ctx.spans)
            except Exception as e:  # noqa: BLE001
                log.warning("async memory extraction failed: %s", e)
            await tracer.emit(rec)

        async def events():
            yield {"event": "session", "data": json.dumps({"session_id": sid, "mode": mode})}
            stats = RunStats()
            final_text = ""
            err_msg: str | None = None
            async for ev in engine.run(
                sess.history, req.message, ctx, stats, context_state=sess.context_state, trace=trace_ctx
            ):
                if ev.type == "final":
                    final_text = str(ev.data.get("content", ""))
                elif ev.type == "error":
                    err_msg = str(ev.data.get("message", ""))
                yield {"event": ev.type, "data": json.dumps(ev.data, ensure_ascii=False, default=str)}

            if stats.paused_checkpoint is not None:
                checkpoint_store.save(stats.paused_checkpoint)
                checkpoint_engines[stats.paused_checkpoint.checkpoint_id] = mode

            session_store.save(sess)
            quota_limiter.record_tokens(sess.user_id, stats.usage.total_tokens)
            if err_msg:
                trace_status = "error"
            elif stats.guardrail_blocked:
                trace_status = "blocked"
            elif stats.paused_checkpoint:
                trace_status = "paused"
            else:
                trace_status = "ok"
            trace_rec = trace_ctx.finalize(
                final_answer=final_text,
                status=trace_status,
                error=err_msg,
                steps=stats.steps,
                prompt_tokens=stats.usage.prompt_tokens,
                completion_tokens=stats.usage.completion_tokens,
                reasoning_tokens=stats.usage.reasoning_tokens,
                cache_hit_tokens=stats.usage.cache_hit_tokens,
                saved_tokens=stats.context.saved_tokens,
                first_token_ms=stats.first_token_ms,
            )
            trace_store.save_trace(trace_rec)
            skip_mem = bool(stats.paused_checkpoint or stats.guardrail_blocked or stats.cache_hit)
            task = asyncio.create_task(_post_turn_bg(
                sess.user_id, req.message, "" if skip_mem else final_text, trace_rec
            ))
            bg_tasks.add(task)
            task.add_done_callback(bg_tasks.discard)

            yield {"event": "done", "data": json.dumps({
                "trace_id": trace_rec.trace_id,
                "mode": mode,
                "paused": stats.paused_checkpoint is not None,
                "checkpoint_id": stats.paused_checkpoint.checkpoint_id if stats.paused_checkpoint else None,
                "cache_hit": stats.cache_hit,
                "guardrail_blocked": stats.guardrail_blocked,
                "steps": stats.steps,
                "latency_ms": round(stats.latency_ms),
                "first_token_ms": round(stats.first_token_ms) if stats.first_token_ms else None,
                "tokens": stats.usage.total_tokens,
                "saved_tokens": stats.context.saved_tokens,
                "folded_tools": stats.context.folded_tool_msgs,
                "summarized_turns": stats.context.summarized_turns,
                "cost_cny": trace_rec.cost_cny,
            })}

        return EventSourceResponse(events(), ping=15)

    @app.post("/api/chat/resume")
    async def resume_chat(req: ResumeRequest) -> EventSourceResponse:
        cp = checkpoint_store.get(req.checkpoint_id)
        if cp is None:
            raise HTTPException(404, "checkpoint not found or expired")
        sid = req.session_id or cp.session_id
        sess = session_store.get(sid) or SessionData(session_id=sid, user_id=cp.user_id, resume_id=cp.resume_id)
        if not sess.history:
            sess.history = list(cp.history)
        mode = checkpoint_engines.pop(cp.checkpoint_id, "react")
        engine = engines.get(mode, base_agent)

        action_label = "approve" if req.approved else "reject"
        trace_ctx = TraceContext(
            sid, f"[HITL:{action_label}] {cp.user_message}",
            user_id=sess.user_id, model=s.llm_model, prompt_version=s.prompt_version,
        )
        recalled = await memory_mgr.recall(sess.user_id, cp.user_message, top_k=s.memory_recall_top_k)
        ctx = _build_ctx(sid, sess, [m.content for m in recalled])

        async def _post_resume_bg(uid: str, u_msg: str, a_msg: str, rec) -> None:
            try:
                if a_msg:
                    with trace_ctx.span("memory.consolidate", "memory") as sp:
                        ops = await memory_mgr.extract_and_consolidate(uid, u_msg, a_msg)
                        sp.meta["ops"] = [o.get("op") for o in ops]
                    rec.spans = list(trace_ctx.spans)
            except Exception as e:  # noqa: BLE001
                log.warning("async memory extraction failed: %s", e)
            await tracer.emit(rec)

        async def events():
            yield {"event": "session", "data": json.dumps({"session_id": sid, "resumed": True})}
            stats = RunStats()
            final_text = ""
            err_msg: str | None = None
            resume_kwargs: dict[str, Any] = {
                "approved": req.approved,
                "reason": req.reason,
                "stats": stats,
                "context_state": sess.context_state,
                "trace": trace_ctx,
            }
            if mode != "langgraph":
                resume_kwargs["edited_arguments"] = req.edited_arguments
            async for ev in engine.resume(cp, sess.history, ctx, **resume_kwargs):
                if ev.type == "final":
                    final_text = str(ev.data.get("content", ""))
                elif ev.type == "error":
                    err_msg = str(ev.data.get("message", ""))
                yield {"event": ev.type, "data": json.dumps(ev.data, ensure_ascii=False, default=str)}

            if stats.paused_checkpoint is not None:
                checkpoint_store.save(stats.paused_checkpoint)
                checkpoint_engines[stats.paused_checkpoint.checkpoint_id] = mode
            else:
                checkpoint_store.delete(cp.checkpoint_id)

            session_store.save(sess)
            trace_rec = trace_ctx.finalize(
                final_answer=final_text,
                status="error" if err_msg else ("paused" if stats.paused_checkpoint else "ok"),
                error=err_msg,
                steps=stats.steps,
                prompt_tokens=stats.usage.prompt_tokens,
                completion_tokens=stats.usage.completion_tokens,
                reasoning_tokens=stats.usage.reasoning_tokens,
                cache_hit_tokens=stats.usage.cache_hit_tokens,
                saved_tokens=stats.context.saved_tokens,
                first_token_ms=stats.first_token_ms,
            )
            trace_store.save_trace(trace_rec)
            task = asyncio.create_task(_post_resume_bg(
                sess.user_id, cp.user_message, "" if stats.paused_checkpoint else final_text, trace_rec
            ))
            bg_tasks.add(task)
            task.add_done_callback(bg_tasks.discard)

            yield {"event": "done", "data": json.dumps({
                "trace_id": trace_rec.trace_id,
                "mode": mode,
                "paused": stats.paused_checkpoint is not None,
                "checkpoint_id": stats.paused_checkpoint.checkpoint_id if stats.paused_checkpoint else None,
                "cache_hit": stats.cache_hit,
                "guardrail_blocked": stats.guardrail_blocked,
                "steps": stats.steps,
                "latency_ms": round(stats.latency_ms),
                "first_token_ms": round(stats.first_token_ms) if stats.first_token_ms else None,
                "tokens": stats.usage.total_tokens,
                "cost_cny": trace_rec.cost_cny,
            })}

        return EventSourceResponse(events(), ping=15)

    return app


app = create_app()
