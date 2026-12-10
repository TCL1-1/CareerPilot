"""Incremental indexer for KB documents and job postings (SHA-256 content_hash based)."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from app.rag.chunker import chunk_document
from app.rag.embeddings import Embedder
from app.rag.job_search import JobRecord
from app.rag.parser import content_hash, infer_job_fields
from app.store import Document, _parse
from app.store.pg import PGStore

log = logging.getLogger(__name__)


@dataclass
class IndexStats:
    total: int = 0
    indexed: int = 0
    skipped: int = 0
    deleted: int = 0
    chunks: int = 0


def load_kb_documents(dirs: list[Path]) -> list[Document]:
    docs: dict[str, Document] = {}
    for d in dirs:
        if not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            doc = _parse(p, "kb")
            docs[doc.id] = doc
    return list(docs.values())


def load_all_jobs(fixture_jobs_dir: Path, seed_jobs_path: Path | None = None) -> list[JobRecord]:
    jobs: dict[str, JobRecord] = {}
    if fixture_jobs_dir.exists():
        for p in sorted(fixture_jobs_dir.glob("*.md")):
            doc = _parse(p, "job")
            info = infer_job_fields(doc.content)
            jobs[doc.id] = JobRecord(
                id=doc.id, title=info["title"], company=info["company"], city=info["city"],
                job_type=info["job_type"], category=info["category"], content=doc.content,
                salary_min_k=info["salary_min_k"], salary_max_k=info["salary_max_k"],
                salary_months=info["salary_months"], daily_wage=info["daily_wage"],
                education=info["education"], min_years=info["min_years"], max_years=info["max_years"],
                source="fixture",
            )
    if seed_jobs_path and seed_jobs_path.exists():
        for item in json.loads(seed_jobs_path.read_text(encoding="utf-8")):
            rec = JobRecord(**item)
            jobs[rec.id] = rec
    return list(jobs.values())


async def sync_kb_to_pg(
    pg: PGStore,
    embedder: Embedder,
    kb_dirs: list[Path],
    strategies: tuple[str, ...] = ("markdown", "fixed"),
    force: bool = False,
) -> IndexStats:
    docs = load_kb_documents(kb_dirs)
    existing = pg.kb_hashes()
    stats = IndexStats(total=len(docs))

    current_ids = {d.id for d in docs}
    stale = sorted(set(existing) - current_ids)
    if stale:
        pg.delete_kb_docs(stale)
        stats.deleted = len(stale)

    for doc in docs:
        h = content_hash(f"{doc.title}\n{doc.content}")
        present_strats = pg.kb_strategies_for_doc(doc.id) if doc.id in existing else set()
        if not force and existing.get(doc.id) == h and set(strategies) <= present_strats:
            stats.skipped += 1
            continue

        tags_raw = doc.meta.get("tags", "").strip("[]")
        tags = [t.strip() for t in tags_raw.split(",") if t.strip()]
        pg.upsert_kb_doc(doc.id, doc.title, tags, doc.content, h)

        for strat in strategies:
            chunks = chunk_document(doc.id, doc.title, doc.content, strategy=strat)
            vecs = await embedder.embed([c.content for c in chunks])
            pg.replace_kb_chunks(doc.id, strat, chunks, vecs)
            stats.chunks += len(chunks)
        stats.indexed += 1
        log.info("indexed kb %s (%s)", doc.id, doc.title)
    return stats


async def sync_jobs_to_pg(
    pg: PGStore,
    embedder: Embedder,
    fixture_jobs_dir: Path,
    seed_jobs_path: Path | None = None,
    force: bool = False,
) -> IndexStats:
    jobs = load_all_jobs(fixture_jobs_dir, seed_jobs_path)
    existing = pg.job_hashes()
    stats = IndexStats(total=len(jobs))

    to_embed: list[JobRecord] = []
    for j in jobs:
        h = content_hash(f"{j.title}|{j.company}|{j.city}|{j.job_type}|{j.category}|{j.content}")
        if not force and existing.get(j.id) == h:
            stats.skipped += 1
            continue
        to_embed.append(j)

    if to_embed:
        texts = [f"{j.title} | {j.company} | {j.city} | {j.job_type} | {j.category}\n{j.content}" for j in to_embed]
        vecs = await embedder.embed(texts)
        for j, v in zip(to_embed, vecs, strict=True):
            j.embedding = v
            pg.upsert_job(j)
            stats.indexed += 1
    return stats


def sync_resumes_to_pg(pg: PGStore, resumes_dir: Path) -> int:
    count = 0
    if not resumes_dir.exists():
        return 0
    for p in sorted(resumes_dir.glob("*.md")):
        doc = _parse(p, "resume")
        pg.upsert_resume(doc.id, doc.title, doc.content, filename=p.name)
        count += 1
    return count
