"""PostgreSQL + pgvector persistence backend (Stage 2)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.memory.long_term import MemoryRecord
from app.observability.tracer import SpanRecord, TraceRecord
from app.rag.chunker import Chunk
from app.rag.job_search import JobFilter, JobRecord
from app.rag.parser import content_hash
from app.rag.retriever import IndexedChunk
from app.store import Application, Document, Reminder

SCHEMA_SQL = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


def _configure(conn: psycopg.Connection) -> None:
    register_vector(conn)


class PGStore:
    """Thread-safe PostgreSQL + pgvector repository implementing ChunkBackend & JobBackend."""

    def __init__(self, dsn: str):
        self.dsn = dsn
        self.ensure_schema()
        self.pool = ConnectionPool(dsn, min_size=1, max_size=8, configure=_configure,
                                   kwargs={"row_factory": dict_row})

    def ensure_schema(self) -> None:
        with psycopg.connect(self.dsn, autocommit=True) as conn:
            conn.execute(SCHEMA_SQL)

    def close(self) -> None:
        self.pool.close()

    # ------------------------------------------------------------------ KB docs & chunks
    def kb_hashes(self) -> dict[str, str]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT doc_id, content_hash FROM kb_docs").fetchall()
            return {r["doc_id"]: r["content_hash"] for r in rows}

    def kb_strategies_for_doc(self, doc_id: str) -> set[str]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT DISTINCT strategy FROM kb_chunks WHERE doc_id = %s", (doc_id,)).fetchall()
            return {r["strategy"] for r in rows}

    def upsert_kb_doc(self, doc_id: str, title: str, tags: list[str], content: str, doc_hash: str) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO kb_docs (doc_id, title, tags, content, content_hash, updated_at)
                VALUES (%s, %s, %s, %s, %s, NOW())
                ON CONFLICT (doc_id) DO UPDATE SET
                    title = EXCLUDED.title, tags = EXCLUDED.tags, content = EXCLUDED.content,
                    content_hash = EXCLUDED.content_hash, updated_at = NOW()
                """,
                (doc_id, title, tags, content, doc_hash),
            )

    def replace_kb_chunks(self, doc_id: str, strategy: str, chunks: list[Chunk],
                          embeddings: list[list[float]]) -> None:
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM kb_chunks WHERE doc_id = %s AND strategy = %s", (doc_id, strategy))
            with conn.cursor() as cur:
                cur.executemany(
                    """
                    INSERT INTO kb_chunks (doc_id, chunk_index, strategy, heading, content, token_count, embedding)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    [(doc_id, c.chunk_index, strategy, c.heading, c.content, c.token_count, vec)
                     for c, vec in zip(chunks, embeddings, strict=True)],
                )

    def delete_kb_docs(self, doc_ids: list[str]) -> None:
        if not doc_ids:
            return
        with self.pool.connection() as conn:
            conn.execute("DELETE FROM kb_docs WHERE doc_id = ANY(%s)", (doc_ids,))

    def all_chunks(self, strategy: str) -> list[IndexedChunk]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT c.doc_id, d.title, c.heading, c.chunk_index, c.content
                FROM kb_chunks c JOIN kb_docs d ON c.doc_id = d.doc_id
                WHERE c.strategy = %s
                ORDER BY c.doc_id, c.chunk_index
                """,
                (strategy,),
            ).fetchall()
            return [
                IndexedChunk(f"{r['doc_id']}#{r['chunk_index']}", r["doc_id"], r["title"],
                             r["heading"], r["chunk_index"], r["content"])
                for r in rows
            ]

    def vector_search(self, query_vec: list[float], strategy: str, top_k: int) -> list[tuple[IndexedChunk, float]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT c.doc_id, d.title, c.heading, c.chunk_index, c.content,
                       1 - (c.embedding <=> %s::vector) AS similarity
                FROM kb_chunks c JOIN kb_docs d ON c.doc_id = d.doc_id
                WHERE c.strategy = %s AND c.embedding IS NOT NULL
                ORDER BY c.embedding <=> %s::vector
                LIMIT %s
                """,
                (query_vec, strategy, query_vec, top_k),
            ).fetchall()
            return [
                (IndexedChunk(f"{r['doc_id']}#{r['chunk_index']}", r["doc_id"], r["title"],
                              r["heading"], r["chunk_index"], r["content"]), float(r["similarity"]))
                for r in rows
            ]

    # ------------------------------------------------------------------ Resumes
    def upsert_resume(self, resume_id: str, title: str, content: str, *, filename: str | None = None,
                      masked_content: str | None = None, embedding: list[float] | None = None) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO resumes (id, title, filename, content, masked_content, embedding)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, filename = EXCLUDED.filename, content = EXCLUDED.content,
                    masked_content = EXCLUDED.masked_content,
                    embedding = COALESCE(EXCLUDED.embedding, resumes.embedding)
                """,
                (resume_id, title, filename, content, masked_content, embedding),
            )

    def get_resume(self, resume_id: str) -> Document | None:
        with self.pool.connection() as conn:
            r = conn.execute("SELECT id, title, content, masked_content FROM resumes WHERE id = %s",
                             (resume_id,)).fetchone()
            if not r:
                return None
            return Document(r["id"], "resume", r["title"], r["masked_content"] or r["content"])

    def list_resumes(self) -> list[dict[str, str]]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT id, title FROM resumes ORDER BY created_at DESC, id").fetchall()
            return [{"id": r["id"], "title": r["title"]} for r in rows]

    # ------------------------------------------------------------------ Jobs
    def job_hashes(self) -> dict[str, str]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT id, COALESCE(content_hash, '') AS h FROM jobs").fetchall()
            return {r["id"]: r["h"] for r in rows}

    def upsert_job(self, job: JobRecord) -> None:
        h = content_hash(f"{job.title}|{job.company}|{job.city}|{job.job_type}|{job.category}|{job.content}")
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO jobs (id, title, company, city, job_type, category, salary_min_k, salary_max_k,
                                  salary_months, daily_wage, education, min_years, max_years, content,
                                  content_hash, source, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, company = EXCLUDED.company, city = EXCLUDED.city,
                    job_type = EXCLUDED.job_type, category = EXCLUDED.category,
                    salary_min_k = EXCLUDED.salary_min_k, salary_max_k = EXCLUDED.salary_max_k,
                    salary_months = EXCLUDED.salary_months, daily_wage = EXCLUDED.daily_wage,
                    education = EXCLUDED.education, min_years = EXCLUDED.min_years, max_years = EXCLUDED.max_years,
                    content = EXCLUDED.content, content_hash = EXCLUDED.content_hash,
                    source = EXCLUDED.source, embedding = COALESCE(EXCLUDED.embedding, jobs.embedding)
                """,
                (job.id, job.title, job.company, job.city, job.job_type, job.category, job.salary_min_k,
                 job.salary_max_k, job.salary_months, job.daily_wage, job.education, job.min_years,
                 job.max_years, job.content, h, job.source, job.embedding),
            )

    def get_job(self, job_id: str) -> JobRecord | None:
        with self.pool.connection() as conn:
            r = conn.execute(
                """
                SELECT id, title, company, city, job_type, category, salary_min_k, salary_max_k,
                       salary_months, daily_wage, education, min_years, max_years, content, source
                FROM jobs WHERE id = %s
                """,
                (job_id,),
            ).fetchone()
            return self._row_to_job(r) if r else None

    @staticmethod
    def _filter_sql(flt: JobFilter) -> tuple[str, list[Any]]:
        clauses: list[str] = ["TRUE"]
        params: list[Any] = []
        if flt.city:
            clauses.append("city ILIKE %s")
            params.append(f"%{flt.city.strip()}%")
        if flt.job_type:
            clauses.append("job_type = %s")
            params.append(flt.job_type.strip())
        if flt.category:
            clauses.append("category ILIKE %s")
            params.append(f"%{flt.category.strip()}%")
        if flt.min_salary_k is not None:
            clauses.append("COALESCE(salary_max_k, salary_min_k) >= %s")
            params.append(flt.min_salary_k)
        return " AND ".join(clauses), params

    @staticmethod
    def _row_to_job(r: dict[str, Any]) -> JobRecord:
        return JobRecord(
            id=r["id"], title=r["title"], company=r["company"], city=r["city"],
            job_type=r["job_type"], category=r["category"], content=r["content"],
            salary_min_k=r["salary_min_k"], salary_max_k=r["salary_max_k"],
            salary_months=r["salary_months"], daily_wage=r["daily_wage"],
            education=r["education"], min_years=r["min_years"], max_years=r["max_years"],
            source=r["source"],
        )

    def filter_jobs(self, flt: JobFilter) -> list[JobRecord]:
        where, params = self._filter_sql(flt)
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, title, company, city, job_type, category, salary_min_k, salary_max_k,
                       salary_months, daily_wage, education, min_years, max_years, content, source
                FROM jobs WHERE {where} ORDER BY created_at DESC, id
                """,
                params,
            ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def vector_search_jobs(self, query_vec: list[float], flt: JobFilter, top_k: int) -> list[tuple[JobRecord, float]]:
        where, params = self._filter_sql(flt)
        with self.pool.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT id, title, company, city, job_type, category, salary_min_k, salary_max_k,
                       salary_months, daily_wage, education, min_years, max_years, content, source,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM jobs
                WHERE {where} AND embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                [query_vec, *params, query_vec, top_k],
            ).fetchall()
            return [(self._row_to_job(r), float(r["similarity"])) for r in rows]

    # ------------------------------------------------------------------ Applications & Reminders
    def add_application(self, session_id: str, app: Application) -> Application:
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO applications (session_id, company, position, status, job_id, note)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (session_id, app.company, app.position, app.status, app.job_id, app.note),
            )
        return app

    def list_applications(self, session_id: str, status: str | None = None) -> list[Application]:
        with self.pool.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT company, position, status, job_id, note, updated_at "
                    "FROM applications WHERE session_id = %s AND status = %s ORDER BY id",
                    (session_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT company, position, status, job_id, note, updated_at "
                    "FROM applications WHERE session_id = %s ORDER BY id",
                    (session_id,),
                ).fetchall()
            return [
                Application(r["company"], r["position"], r["status"], r["job_id"], r["note"],
                            r["updated_at"].isoformat(timespec="seconds"))
                for r in rows
            ]

    def update_application(self, session_id: str, company: str, status: str,
                           note: str | None = None) -> list[Application]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                UPDATE applications
                SET status = %s, note = COALESCE(%s, note), updated_at = NOW()
                WHERE session_id = %s AND (company ILIKE %s OR %s ILIKE '%%' || company || '%%')
                RETURNING company, position, status, job_id, note, updated_at
                """,
                (status, note, session_id, f"%{company.strip()}%", company.strip()),
            ).fetchall()
            return [
                Application(r["company"], r["position"], r["status"], r["job_id"], r["note"],
                            r["updated_at"].isoformat(timespec="seconds"))
                for r in rows
            ]

    def add_reminder(self, session_id: str, r: Reminder) -> Reminder:
        with self.pool.connection() as conn:
            conn.execute("INSERT INTO reminders (session_id, title, due) VALUES (%s, %s, %s)",
                         (session_id, r.title, r.due))
        return r

    # ------------------------------------------------------------------ Long-term Memories (Stage 3)
    @staticmethod
    def _row_to_memory(r: dict[str, Any]) -> MemoryRecord:
        return MemoryRecord(
            id=int(r["id"]), user_id=r["user_id"], mem_type=r["mem_type"], key_topic=r["key_topic"],
            content=r["content"], importance=float(r["importance"]), status=r["status"],
            created_at=r["created_at"], updated_at=r["updated_at"], last_accessed_at=r["last_accessed_at"],
        )

    def list_memories(self, user_id: str, status: str = "active") -> list[MemoryRecord]:
        with self.pool.connection() as conn:
            if status == "all":
                rows = conn.execute(
                    "SELECT id, user_id, mem_type, key_topic, content, importance, status, "
                    "created_at, updated_at, last_accessed_at FROM memories WHERE user_id = %s "
                    "ORDER BY importance DESC, id DESC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, user_id, mem_type, key_topic, content, importance, status, "
                    "created_at, updated_at, last_accessed_at FROM memories WHERE user_id = %s AND status = %s "
                    "ORDER BY importance DESC, id DESC",
                    (user_id, status),
                ).fetchall()
            return [self._row_to_memory(r) for r in rows]

    def add_memory(self, rec: MemoryRecord) -> MemoryRecord:
        with self.pool.connection() as conn:
            r = conn.execute(
                """
                INSERT INTO memories (user_id, mem_type, key_topic, content, importance, status, embedding)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                RETURNING id, user_id, mem_type, key_topic, content, importance, status,
                          created_at, updated_at, last_accessed_at
                """,
                (rec.user_id, rec.mem_type, rec.key_topic, rec.content, rec.importance, rec.status, rec.embedding),
            ).fetchone()
            assert r is not None
            return self._row_to_memory(r)

    def supersede_memory(self, mem_id: int) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE memories SET status = 'superseded', updated_at = NOW() WHERE id = %s", (mem_id,))

    def archive_memory(self, mem_id: int) -> None:
        with self.pool.connection() as conn:
            conn.execute("UPDATE memories SET status = 'archived', updated_at = NOW() WHERE id = %s", (mem_id,))

    def delete_memory(self, mem_id: int) -> bool:
        with self.pool.connection() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = %s", (mem_id,))
            return cur.rowcount > 0

    def touch_memories(self, mem_ids: list[int]) -> None:
        if not mem_ids:
            return
        with self.pool.connection() as conn:
            conn.execute("UPDATE memories SET last_accessed_at = NOW() WHERE id = ANY(%s)", (mem_ids,))

    def vector_search_memories(
        self, user_id: str, query_vec: list[float], top_k: int
    ) -> list[tuple[MemoryRecord, float]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT id, user_id, mem_type, key_topic, content, importance, status,
                       created_at, updated_at, last_accessed_at,
                       1 - (embedding <=> %s::vector) AS similarity
                FROM memories
                WHERE user_id = %s AND status = 'active' AND embedding IS NOT NULL
                ORDER BY embedding <=> %s::vector
                LIMIT %s
                """,
                (query_vec, user_id, query_vec, top_k),
            ).fetchall()
            return [(self._row_to_memory(r), float(r["similarity"])) for r in rows]

    # ------------------------------------------------------------------ Observability Traces (Stage 4)
    @staticmethod
    def _row_to_trace(r: dict[str, Any]) -> TraceRecord:
        spans_raw = r["spans"] if isinstance(r["spans"], list) else json.loads(r["spans"] or "[]")
        return TraceRecord(
            trace_id=r["trace_id"],
            session_id=r["session_id"],
            user_id=r["user_id"],
            model=r["model"],
            prompt_version=r["prompt_version"],
            user_message=r["user_message"],
            final_preview=r["final_preview"],
            status=r["status"],
            error=r["error"],
            steps=int(r["steps"]),
            prompt_tokens=int(r["prompt_tokens"]),
            completion_tokens=int(r["completion_tokens"]),
            reasoning_tokens=int(r["reasoning_tokens"]),
            cache_hit_tokens=int(r["cache_hit_tokens"]),
            saved_tokens=int(r["saved_tokens"]),
            cost_cny=float(r["cost_cny"]),
            latency_ms=float(r["latency_ms"]),
            first_token_ms=float(r["first_token_ms"]) if r["first_token_ms"] is not None else None,
            spans=[SpanRecord(**sp) for sp in spans_raw],
            created_at=r["created_at"].isoformat(timespec="seconds"),
        )

    def save_trace(self, trace: TraceRecord) -> None:
        with self.pool.connection() as conn:
            conn.execute(
                """
                INSERT INTO traces (
                    trace_id, session_id, user_id, model, prompt_version, user_message, final_preview,
                    status, error, steps, prompt_tokens, completion_tokens, reasoning_tokens,
                    cache_hit_tokens, saved_tokens, cost_cny, latency_ms, first_token_ms, spans
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (trace_id) DO UPDATE SET
                    final_preview = EXCLUDED.final_preview, status = EXCLUDED.status, error = EXCLUDED.error,
                    steps = EXCLUDED.steps, prompt_tokens = EXCLUDED.prompt_tokens,
                    completion_tokens = EXCLUDED.completion_tokens, reasoning_tokens = EXCLUDED.reasoning_tokens,
                    cache_hit_tokens = EXCLUDED.cache_hit_tokens, saved_tokens = EXCLUDED.saved_tokens,
                    cost_cny = EXCLUDED.cost_cny, latency_ms = EXCLUDED.latency_ms,
                    first_token_ms = EXCLUDED.first_token_ms, spans = EXCLUDED.spans
                """,
                (
                    trace.trace_id, trace.session_id, trace.user_id, trace.model, trace.prompt_version,
                    trace.user_message, trace.final_preview, trace.status, trace.error, trace.steps,
                    trace.prompt_tokens, trace.completion_tokens, trace.reasoning_tokens,
                    trace.cache_hit_tokens, trace.saved_tokens, trace.cost_cny, trace.latency_ms,
                    trace.first_token_ms, json.dumps([s.to_dict() for s in trace.spans], ensure_ascii=False),
                ),
            )

    def list_traces(self, limit: int = 30, session_id: str | None = None) -> list[TraceRecord]:
        with self.pool.connection() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM traces WHERE session_id = %s ORDER BY created_at DESC LIMIT %s",
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM traces ORDER BY created_at DESC LIMIT %s",
                    (limit,),
                ).fetchall()
            return [self._row_to_trace(r) for r in rows]

    def get_trace(self, trace_id: str) -> TraceRecord | None:
        with self.pool.connection() as conn:
            r = conn.execute("SELECT * FROM traces WHERE trace_id = %s", (trace_id,)).fetchone()
            return self._row_to_trace(r) if r else None
